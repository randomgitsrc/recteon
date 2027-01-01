"""FastAPI application factory and main entry point."""

import asyncio
import hmac
import logging
import os
import shutil
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text

from recteon import __version__
from recteon.api.rate_limit import limiter
from recteon.config import RecteonConfig
from recteon.database import init_db
from recteon.exceptions import RecteonError
from recteon.security.credential import CREDENTIAL_PREFIXES

logger = logging.getLogger(__name__)

# contract: G11-C1
FRONTEND_ROUTES = frozenset(
    {
        "",
        "explore",
        "publish",
        "settings",
        "settings/apikeys",
        "stars",
        "teams",
        "admin",
        "oauth/authorize",
    }
)


def _prefers_json(accept_header: str | None) -> bool:
    if not accept_header:
        return False
    html_acceptable = False
    json_acceptable = False
    for item in accept_header.split(","):
        item = item.strip()
        if not item:
            continue
        media = item.split(";")[0].strip()
        q = 1.0
        for param in item.split(";")[1:]:
            param = param.strip()
            if param.startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 1.0
        if media in ("text/html", "application/xhtml+xml") and q > 0:
            html_acceptable = True
        elif media == "application/json" and q > 0:
            json_acceptable = True
    return json_acceptable and not html_acceptable


def _is_frontend_route(path: str) -> bool:
    if path in FRONTEND_ROUTES:
        return True
    return path.startswith("users/")


def _get_live_entry(request: Request, slug: str):
    from sqlmodel import Session, select

    from recteon.models import Entry, EntryStatus

    engine = request.app.state.engine
    with Session(engine) as session:
        return session.exec(
            select(Entry).where(
                Entry.slug == slug,
                Entry.status != EntryStatus.ARCHIVED,
            )
        ).first()


def _slug_exists(request: Request, slug: str) -> bool:
    return _get_live_entry(request, slug) is not None


def _inject_link(html: bytes, slug: str) -> bytes:
    link_tag = f'<link rel="alternate" type="application/json" href="/api/v1/entries/{slug}/raw" />'
    return html.replace(b"</head>", f"{link_tag}\n</head>".encode())


def _inject_og_meta(html: bytes, entry) -> bytes:
    import html as html_lib

    is_public = bool(
        entry is not None
        and getattr(entry, "is_public", False)
        and getattr(entry, "team_id", None) is None
    )
    if is_public:
        raw_title = (getattr(entry, "summary", None) or getattr(entry, "slug", "") or "Recteon").strip()
        og_title = html_lib.escape(raw_title, quote=True)
        og_desc = "Rendered for humans. Structured for agents."
    else:
        og_title = "Private Artifact on Recteon"
        og_desc = "Sign in or use a valid share link to view this artifact on Recteon."

    meta_tags = (
        f'<meta property="og:title" content="{og_title}" />\n'
        f'<meta property="og:description" content="{og_desc}" />\n'
        f'<meta name="twitter:card" content="summary" />\n'
        f'<meta name="twitter:title" content="{og_title}" />'
    )
    return html.replace(b"</head>", f"{meta_tags}\n</head>".encode())


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager.

    Handles startup and shutdown events.
    """
    config: RecteonConfig = app.state.config
    logger.info(f"Starting Recteon server v{app.version}")
    logger.info(f"Data directory: {config.data_dir}")
    logger.info(f"Database: {config.db_path}")

    init_db(config.db_path, oauth_enabled=config.oauth.enabled)

    cleanup_task: asyncio.Task | None = None
    interval = config.cleanup.interval_seconds

    if interval > 0:
        admin_service = app.state.admin_service
        check_on_start = config.cleanup.check_on_start

        async def cleanup_loop():
            if check_on_start:
                logger.info("Cleanup: running initial check (check_on_start=True)")
                try:
                    loop = asyncio.get_running_loop()
                    result = await loop.run_in_executor(None, admin_service.cleanup_expired)
                    logger.info(
                        "Cleanup: archived=%d, deleted=%d, freed=%.2fMB",
                        result.archived_count,
                        result.deleted_count,
                        result.freed_mb,
                    )
                except Exception:
                    logger.exception("Cleanup: initial check failed")

            while True:
                await asyncio.sleep(interval)
                try:
                    loop = asyncio.get_running_loop()
                    result = await loop.run_in_executor(None, admin_service.cleanup_expired)
                    logger.info(
                        "Cleanup: archived=%d, deleted=%d, freed=%.2fMB",
                        result.archived_count,
                        result.deleted_count,
                        result.freed_mb,
                    )
                except Exception:
                    logger.exception("Cleanup: periodic check failed")

        cleanup_task = asyncio.create_task(cleanup_loop())
        logger.info("Cleanup background task started (interval=%ds)", interval)
    else:
        logger.info("Cleanup background task disabled (interval=0)")

    yield

    if cleanup_task and not cleanup_task.done():
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError, asyncio.TimeoutError):
            await asyncio.wait_for(cleanup_task, timeout=30)
        logger.info("Cleanup background task cancelled")

    logger.info("Shutting down Recteon server")


def create_app(
    data_dir: Path | None = None,
    db_path: Path | None = None,
    base_url: str | None = None,
    rate_limit_enabled: bool | None = None,
    rate_limit_login_per_minute: int | None = None,
    rate_limit_per_minute: int | None = None,
    rate_limit_authenticated_per_minute: int | None = None,
    config: RecteonConfig | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application.

    This factory function creates a new app instance with all
    configurations, middleware, and routes. Use this in tests
    with custom data_dir/db_path.

    Args:
        data_dir: Optional data directory override
        db_path: Optional database path override
        base_url: Optional external base URL override
        rate_limit_enabled: Optional rate limit override
        config: Optional pre-built RecteonConfig (skips file/env loading)

    Returns:
        Configured FastAPI application
    """
    app = FastAPI(
        title="Recteon",
        description="A lightweight code & document formatting display service",
        version=__version__,
        lifespan=lifespan,
    )

    # Load configuration
    loaded_config = config if config is not None else RecteonConfig()
    if data_dir:
        loaded_config.storage.data_dir = data_dir
    if db_path:
        loaded_config.storage.db_path = db_path
    if base_url:
        loaded_config.server.base_url = base_url
    if rate_limit_enabled is not None:
        loaded_config.server.rate_limit_enabled = rate_limit_enabled
    if rate_limit_login_per_minute is not None:
        loaded_config.server.rate_limit_login_per_minute = rate_limit_login_per_minute
    if rate_limit_per_minute is not None:
        loaded_config.server.rate_limit_per_minute = rate_limit_per_minute
    if rate_limit_authenticated_per_minute is not None:
        loaded_config.server.rate_limit_authenticated_per_minute = rate_limit_authenticated_per_minute
    app.state.config = loaded_config

    # Maintain backward-compatible local variable
    config = loaded_config

    # Ensure directories exist
    config.data_dir.mkdir(parents=True, exist_ok=True)

    # Initialize database and services
    engine = init_db(
        config.db_path,
        run_migrations=True,
        oauth_enabled=config.oauth.enabled,
        data_dir=config.data_dir,
    )
    from recteon.services.revision_resolver import ensure_g16_b1_columns

    ensure_g16_b1_columns(engine)
    app.state.engine = engine

    from recteon.services.admin_service import AdminService
    from recteon.services.apikey_service import ApiKeyService
    from recteon.services.entry_service import EntryService
    from recteon.services.read_tracking_service import ReadTrackingService
    from recteon.services.revision_service import RevisionService
    from recteon.services.share_service import ShareService
    from recteon.services.team_service import TeamService
    from recteon.storage import StorageManager

    storage = StorageManager(config=config)
    revision_service = RevisionService(engine=engine, storage=storage, config=config)

    from recteon.text_utils import preload_jieba

    preload_jieba()

    from recteon.database import backfill_archive_delete_at, backfill_fts_content

    backfill_fts_content(engine, storage)
    backfill_archive_delete_at(engine, config.cleanup.archive_retention_days)

    share_service = ShareService(engine=engine, config=config)
    read_tracking_service = ReadTrackingService(engine=engine)
    read_tracking_service.backfill_stats()
    from recteon.services.star_service import StarService

    star_service = StarService(engine=engine)
    team_service = TeamService(engine=engine)
    entry_service = EntryService(
        engine=engine, storage=storage, config=config,
        read_tracking_service=read_tracking_service,
        share_service=share_service,
    )
    apikey_service = ApiKeyService(engine=engine)
    admin_service = AdminService(
        engine=engine, storage=storage, config=config,
        entry_service=entry_service,
        star_service=star_service,
    )
    app.state.entry_service = entry_service
    app.state.revision_service = revision_service
    from recteon.services.upload_session_service import UploadSessionService

    app.state.upload_session_service = UploadSessionService(engine, entry_service)
    from recteon.services.download_session_service import DownloadSessionService

    app.state.download_session_service = DownloadSessionService(engine, entry_service)
    app.state.apikey_service = apikey_service
    app.state.admin_service = admin_service
    app.state.share_service = share_service
    app.state.star_service = star_service
    app.state.team_service = team_service
    app.state.read_tracking_service = read_tracking_service

    # Setup CORS - use config or default
    cors_origins = getattr(config, "cors_origins", ["http://localhost:5173"])
    if isinstance(cors_origins, str):
        cors_origins = cors_origins.split(",")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins or ["http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Security headers middleware
    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        is_render_route = path.endswith("/render") and "/files/" in path
        is_raw_or_file_route = path.startswith("/api/v1/entries/") and (
            path.endswith("/raw") or "/files/" in path
        )
        is_download_session_route = path.startswith("/api/v1/download-sessions/")
        is_slug_display_route = (
            not path.startswith("/api")
            and path not in ("/", "/health", "/metrics", "/llms.txt")
            and not path.startswith(("/assets", "/oauth", "/.well-known"))
            and not _is_frontend_route(path.lstrip("/"))
        )
        has_share_param = "share=" in request.url.query
        if path.startswith("/api") or path == "/health" or path == "/metrics":
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
            if (
                has_share_param
                or is_render_route
                or is_raw_or_file_route
                or is_download_session_route
            ):
                response.headers["Referrer-Policy"] = "no-referrer"
            else:
                response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            if is_render_route:
                # render route sets its own CSP and intentionally omits X-Frame-Options
                pass
            else:
                response.headers["X-Frame-Options"] = "DENY"
                response.headers["Content-Security-Policy"] = (
                    "default-src 'none'; frame-ancestors 'none'"
                )
        elif (
            path == "/"
            or path.startswith("/assets")
            or (not path.startswith("/api") and not path.startswith("/health"))
        ):
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            if response.status_code == 200:
                content_type = response.headers.get("content-type", "")
                if path.startswith("/assets/"):
                    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                elif not content_type.startswith("text/html") and (
                    path.startswith(("/js/", "/css/", "/fonts/", "/vendor/", "/wasm/"))
                    or path in ("/logo.svg", "/favicon.ico")
                ):
                    response.headers["Cache-Control"] = (
                        "public, max-age=86400, stale-while-revalidate=604800"
                    )
            if has_share_param or is_slug_display_route:
                response.headers["Referrer-Policy"] = "no-referrer"
                response.headers["X-Robots-Tag"] = "noindex, nofollow"
            else:
                response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-eval'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' blob: data:; "
                "media-src 'self' blob: data:; "
                "font-src 'self' data:; "
                "connect-src 'self'; "
                "frame-src 'self' blob:; "
                "worker-src blob:; "
                "frame-ancestors 'none'; "
                "form-action 'none'; "
                "base-uri 'self'"
            )
        return response

    # API key auth middleware (if configured)
    api_key = getattr(config.server, "api_key", "") or getattr(config, "api_key", "")
    if api_key:

        @app.middleware("http")
        async def api_key_auth(request: Request, call_next):
            # Skip auth for health check and metrics
            if request.url.path in ("/health", "/metrics"):
                return await call_next(request)

            # Skip auth for OAuth discovery + protocol endpoints (handlers validate
            # their own credentials; discovery metadata is public by design)
            if request.url.path.startswith(("/.well-known/", "/oauth/")) or (
                request.url.path == "/.well-known"
            ):
                return await call_next(request)

            # Skip auth for static files
            if request.url.path.startswith("/assets") or request.url.path == "/":
                return await call_next(request)

            # Skip auth for auth endpoints (JWT handles these)
            if request.url.path.startswith("/api/v1/auth"):
                return await call_next(request)

            # Skip auth for raw shortlink redirect (target route handles auth)
            path = request.url.path
            if (
                not path.startswith("/")
                or path.startswith("/api")
                or path.startswith("/assets")
                or path.startswith("/health")
            ):
                pass
            elif (
                path.endswith("/raw") and "/" not in path[1:-4]
            ) or (path.endswith(".md") and "/" not in path[1:]):
                # /{slug}/raw and /{slug}.md shortlinks both enforce entry-level
                # access in their route handler; the master key must not shadow them.
                return await call_next(request)

            # Skip auth for API key management endpoints (require JWT)
            if request.url.path.startswith("/api/v1/apikeys"):
                return await call_next(request)

            # Pass through user-level credentials (rc_live_ API keys, at_ OAuth tokens)
            # — both are validated downstream by get_current_user
            x_api_key = request.headers.get("X-API-Key", "")
            if x_api_key.startswith(CREDENTIAL_PREFIXES["API_KEY"]):
                return await call_next(request)

            auth_header = request.headers.get("Authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:]
                if token.startswith(
                    (CREDENTIAL_PREFIXES["API_KEY"], CREDENTIAL_PREFIXES["OAUTH_ACCESS_TOKEN"])
                ):
                    return await call_next(request)
                if token.startswith("dl_") and request.url.path.startswith(
                    "/api/v1/download-sessions/"
                ):
                    return await call_next(request)

            # Check X-API-Key header (global master key, constant-time)
            if x_api_key and hmac.compare_digest(x_api_key, api_key):
                return await call_next(request)

            # Check Authorization: Bearer (master key or cryptographically verified JWT)
            auth_header = request.headers.get("Authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:]
                if token and hmac.compare_digest(token, api_key):
                    return await call_next(request)
                if len(token.split(".")) == 3:
                    from recteon.auth import _load_or_generate_secret_key, decode_access_token

                    secret = _load_or_generate_secret_key(config.auth.secret_key)
                    if decode_access_token(token, secret) is not None:
                        return await call_next(request)

            return JSONResponse(
                status_code=401,
                content={
                    "error": {
                        "code": "UNAUTHORIZED",
                        "message": "Invalid or missing API key",
                        "details": None,
                    }
                },
            )

    # Request logging middleware
    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        start = time.time()
        response = await call_next(request)
        duration = (time.time() - start) * 1000
        logger.info(
            "%s %s → %d (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration,
        )
        return response

    # Configure rate limiter
    app.state.limiter = limiter
    limiter.enabled = config.server.rate_limit_enabled

    # Rate limit exception handler
    @app.exception_handler(RateLimitExceeded)
    async def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded):
        return JSONResponse(
            status_code=429,
            content={
                "error": {"code": "RATE_LIMITED", "message": str(exc.detail), "details": None}
            },
        )

    # Add SlowAPIMiddleware for rate limiting
    from slowapi.middleware import SlowAPIMiddleware

    app.add_middleware(SlowAPIMiddleware)

    # Prometheus instrumentator (middleware must wrap all routes)
    if config.metrics.enabled:
        from prometheus_fastapi_instrumentator import Instrumentator

        _instrumentator = Instrumentator()
        _instrumentator.instrument(app)
        app.state.instrumentator = _instrumentator
        logger.info("Prometheus instrumentator middleware added")
    else:
        app.state.instrumentator = None
        logger.info("Prometheus /metrics endpoint disabled via config")

    # Register API routes
    from recteon.api.admin import router as admin_router
    from recteon.api.apikeys import router as apikeys_router
    from recteon.api.auth import router as auth_router
    from recteon.api.captcha_router import router as captcha_router
    from recteon.api.config_router import router as config_router
    from recteon.api.download_sessions import router as download_sessions_router
    from recteon.api.entries import router as entries_router
    from recteon.api.files import router as files_router
    from recteon.api.revisions import router as revisions_router
    from recteon.api.shares import router as shares_router
    from recteon.api.stars import router as stars_router
    from recteon.api.teams import router as teams_router
    from recteon.api.threads import router as threads_router
    from recteon.api.upload_sessions import router as upload_sessions_router

    app.include_router(auth_router)
    app.include_router(apikeys_router)
    app.include_router(entries_router)
    app.include_router(files_router)
    app.include_router(revisions_router)
    app.include_router(threads_router)
    app.include_router(config_router)
    app.include_router(captcha_router)
    app.include_router(admin_router)
    app.include_router(shares_router)
    app.include_router(stars_router)
    app.include_router(teams_router)
    app.include_router(upload_sessions_router)
    app.include_router(download_sessions_router)

    # --- Rate limit binding (dynamic, respects config values) ---
    from recteon.api.rate_limit import (
        set_captcha_rate_limit,
        set_entries_authenticated_rate_limit,
        set_entries_rate_limit,
        set_login_rate_limit,
        set_oauth_admin_rate_limit,
        set_oauth_consent_rate_limit,
        set_oauth_token_rate_limit,
    )

    login_limit = f"{config.server.rate_limit_login_per_minute}/minute"
    set_login_rate_limit(login_limit)

    captcha_limit = f"{config.server.rate_limit_per_minute}/minute"
    set_captcha_rate_limit(captcha_limit)

    entries_limit = f"{config.server.rate_limit_per_minute}/minute"
    set_entries_rate_limit(entries_limit)

    entries_auth_limit = f"{config.server.rate_limit_authenticated_per_minute}/minute"
    set_entries_authenticated_rate_limit(entries_auth_limit)

    # OAuth AS surface: token / consent / admin-client endpoints are reachable
    # without a session and each does several DB round-trips, so they get the
    # same instance-wide budget as the other write endpoints.
    set_oauth_token_rate_limit(entries_limit)
    set_oauth_consent_rate_limit(entries_limit)
    set_oauth_admin_rate_limit(entries_limit)

    # NOTE (TPV0107, security review high-2): a previous line here did
    # `limiter.default_limits = [captcha_limit]`. That never took effect —
    # slowapi keeps its global limits in the private `_default_limits`
    # attribute, which is only populated through the `Limiter(...)` constructor,
    # so plain attribute assignment was dead code. Endpoints that need a limit
    # now declare it explicitly with `@limiter.limit(...)`. Do not reintroduce
    # attribute-style assignment here.

    # Health check (must be before static files to avoid catch-all route)
    @app.get("/health")
    async def health_check(request: Request):
        config = request.app.state.config
        engine = request.app.state.engine
        checks = {}
        warnings = []

        # Database connectivity
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as e:
            checks["database"] = f"error: {e}"
            warnings.append("database_error")

        # Storage directory accessibility
        data_dir = config.storage.data_dir
        if data_dir.exists() and os.access(data_dir, os.W_OK):
            checks["storage"] = "ok"
        else:
            checks["storage"] = "error: data_dir not accessible"
            warnings.append("storage_error")

        # Disk space
        try:
            usage = shutil.disk_usage(data_dir)
            free_mb = usage.free // (1024 * 1024)
            checks["disk_space_mb"] = free_mb
            if free_mb < config.storage.health_disk_warning_mb:
                warnings.append("disk_space_low")
        except Exception:
            checks["disk_space_mb"] = "unknown"

        fatal_failures = {"database_error", "storage_error"}
        has_fatal = any(w in fatal_failures for w in warnings)
        if has_fatal:
            status = "unhealthy"
        elif warnings:
            status = "degraded"
        else:
            status = "ok"
        result = {"status": status, "version": app.version, "checks": checks}
        if warnings:
            result["warnings"] = warnings
        if has_fatal:
            return JSONResponse(status_code=503, content=result)
        return result

    # Add global exception handler for RecteonError
    @app.exception_handler(RecteonError)
    async def recteon_error_handler(request: Request, exc: RecteonError):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.error_code,
                    "message": str(exc),
                    "details": getattr(exc, "details", None),
                }
            },
        )

    # Add generic exception handler
    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled exception")
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected error occurred",
                    "details": None,
                }
            },
        )

    # Raw shortlink redirect: /{slug}/raw → /api/v1/entries/{slug}/raw
    # Must be registered before _setup_static_files to avoid SPA catch-all
    from fastapi import Depends
    from fastapi.responses import RedirectResponse

    from recteon.auth import resolve_principal

    @app.get("/{slug}/raw")
    async def raw_shortlink(slug: str):
        return RedirectResponse(url=f"/api/v1/entries/{slug}/raw", status_code=302)

    # Zero-friction markdown direct link: /{slug}.md serves the entry's markdown
    # file as text/markdown (T015). Registered before the SPA catch-all so the
    # ".md" suffix is never swallowed as an entry slug.
    @app.get("/{slug}.md")
    async def entry_markdown_direct(
        request: Request,
        slug: str,
        share: str | None = None,
        principal=Depends(resolve_principal),
    ):
        from recteon.api.files import resolve_entry_markdown

        return await resolve_entry_markdown(request, slug, share=share, principal=principal)

    # llms.txt: serve local bundled file directly (works offline / self-hosted),
    # falling back to GitHub raw redirect only when no local llms.txt exists.
    @app.get("/llms.txt")
    async def llms_txt():
        candidates = [
            Path(__file__).resolve().parents[2] / "llms.txt",
            Path(__file__).resolve().parent / "llms.txt",
            Path.cwd() / "llms.txt",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return PlainTextResponse(
                    candidate.read_text(encoding="utf-8"),
                    media_type="text/plain; charset=utf-8",
                )
        return RedirectResponse(
            url="https://github.com/randomgitsrc/recteon/blob/main/llms.txt?raw=true",
            status_code=302,
        )

    # Instance-level robots.txt & RFC 9116 security.txt (excluded from OpenAPI schema)
    from fastapi.responses import PlainTextResponse

    @app.get("/robots.txt", include_in_schema=False)
    async def robots_txt():
        return PlainTextResponse(
            "User-agent: *\nDisallow: /\n",
            media_type="text/plain; charset=utf-8",
        )

    @app.get("/.well-known/security.txt", include_in_schema=False)
    async def security_txt(request: Request):
        base = (config.server.base_url or str(request.base_url)).rstrip("/")
        body = (
            "Contact: https://github.com/randomgitsrc/recteon/security/advisories/new\n"
            "Expires: 2027-12-31T23:59:59Z\n"
            "Preferred-Languages: en, zh\n"
            f"Canonical: {base}/.well-known/security.txt\n"
            "Policy: https://github.com/randomgitsrc/recteon/security/policy\n"
        )
        return PlainTextResponse(body, media_type="text/plain; charset=utf-8")

    # Prometheus /metrics endpoint (must be before SPA catch-all)
    if config.metrics.enabled and app.state.instrumentator is not None:
        app.state.instrumentator.expose(app, endpoint="/metrics")
        logger.info("Prometheus /metrics endpoint exposed")
    else:
        from fastapi import HTTPException

        @app.get("/metrics")
        async def metrics_disabled():
            raise HTTPException(status_code=404, detail="Metrics endpoint is disabled")

    # OAuth 2.1 Authorization Server surface (must be before _setup_static_files so
    # the SPA catch-all cannot swallow /.well-known/*, see BDD-19)
    if config.oauth.enabled:
        from recteon.oauth.server import mount_oauth
        from recteon.oauth.store import register_oauth_token_resolver

        register_oauth_token_resolver()
        mount_oauth(app)

    @app.get("/r/{entry_uid}/{version}")
    async def serve_pinned_revision_route(
        entry_uid: str,
        version: int,
        request: Request,
        share: str | None = None,
    ):
        """Serve pinned revision link ``/r/{entry_uid}/{version}`` without redirecting."""
        from fastapi.responses import FileResponse

        from recteon.api.revisions import resolve_pinned_revision
        from recteon.auth import resolve_principal

        if _prefers_json(request.headers.get("accept")):
            principal = resolve_principal(request)
            return await resolve_pinned_revision(
                entry_uid=entry_uid,
                version=version,
                request=request,
                share=share,
                principal=principal,
            )

        # Serve SPA shell directly (no redirect) when built; fall back to JSON resolver.
        for candidate in (
            Path(__file__).parent.parent.parent / "frontend" / "dist" / "index.html",
            Path(__file__).parent / "static" / "index.html",
        ):
            if candidate.exists() and candidate.is_file():
                return FileResponse(candidate)

        principal = resolve_principal(request)
        return await resolve_pinned_revision(
            entry_uid=entry_uid,
            version=version,
            request=request,
            share=share,
            principal=principal,
        )

    # Static file serving for production SPA build
    _setup_static_files(app)

    return app


def _setup_static_files(app: FastAPI) -> None:
    """Mount static file serving for production SPA build if the dist directory exists."""
    try:
        from fastapi.staticfiles import StaticFiles

        # Look for frontend build in standard locations (in order of preference)
        possible_paths = [
            # Development: frontend/dist (current frontend)
            Path(__file__).parent.parent.parent / "frontend" / "dist",
            # Installed package: recteon/static (package directory)
            Path(__file__).parent / "static",
        ]

        frontend_dist = None
        for path in possible_paths:
            if path.exists() and path.is_dir() and (path / "index.html").exists():
                frontend_dist = path
                break

        if frontend_dist:
            assets_dir = frontend_dist / "assets"
            if assets_dir.exists():
                app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

            @app.get("/")
            async def serve_spa():
                from fastapi.responses import FileResponse

                return FileResponse(frontend_dist / "index.html")

            @app.get("/{path:path}")
            async def serve_spa_catchall(request: Request, path: str):
                from fastapi.responses import FileResponse, HTMLResponse

                if path.startswith("api/") or path.startswith("health"):
                    from fastapi import HTTPException

                    raise HTTPException(status_code=404, detail="Not found")

                # Unknown discovery subpaths must 404 cleanly instead of being
                # treated as an entry slug (BDD-18)
                if path == ".well-known" or path.startswith(".well-known/"):
                    from fastapi import HTTPException

                    raise HTTPException(status_code=404, detail="Not found")

                file_path = frontend_dist / path
                if file_path.exists() and file_path.is_file():
                    return FileResponse(file_path)

                if not _is_frontend_route(path) and _prefers_json(request.headers.get("accept")):
                    from recteon.api.files import resolve_entry_raw

                    return await resolve_entry_raw(request, path)

                index_path = frontend_dist / "index.html"
                html = index_path.read_bytes()

                if not _is_frontend_route(path):
                    live_entry = _get_live_entry(request, path)
                    html = _inject_og_meta(html, live_entry)
                    if live_entry is not None:
                        html = _inject_link(html, path)
                        link_value = (
                            f'</api/v1/entries/{path}/raw>; rel="alternate"; type="application/json"'
                        )
                        return HTMLResponse(
                            content=html,
                            headers={"Link": link_value},
                        )

                return HTMLResponse(content=html)

            logger.info("Serving frontend SPA from %s", frontend_dist)
    except Exception:
        # Frontend not built yet, that's ok
        pass


def get_app() -> FastAPI:
    """Lazy app factory for uvicorn.

    Use this with uvicorn's factory mode to avoid import-time side effects:
        uvicorn recteon.main:get_app --factory

    Returns:
        FastAPI application instance
    """
    return create_app()
