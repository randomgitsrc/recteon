"""Consent CSRF protection: same-origin verification + single-use synchronizer token.

BDD-45 requires two independent defences on the consent endpoint:

1. ``Origin`` (or ``Referer`` when ``Origin`` is absent) must resolve to a
   same-origin/allowed origin.  Cookie ``SameSite`` alone is explicitly not
   accepted as the only barrier — the reverse control in
   ``test_bdd_45_rejects_cross_origin_and_cross_referer_even_with_cookie_and_token``
   carries a valid victim cookie and a valid token and still must be rejected.
2. The ``X-CSRF-Token`` header must hash-match a *pending* ``OAuthConsentPending``
   row which is atomically consumed by this verification, so a replayed token
   can never produce a second grant.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Request

from recteon.exceptions import ForbiddenError
from recteon.models import OAuthConsentPending, User
from recteon.oauth.store import OAuthStore

CSRF_HEADER_NAME = "X-CSRF-Token"

PENDING_STATUS_CONSUMED = "consumed"


def get_oauth_store(request: Request) -> OAuthStore:
    """Return the per-app :class:`OAuthStore`, caching it on ``app.state``."""
    app = request.app
    cached = getattr(app.state, "oauth_store", None)
    if isinstance(cached, OAuthStore):
        return cached
    store = OAuthStore(engine=app.state.engine, config=getattr(app.state, "config", None))
    app.state.oauth_store = store
    return store


def _origin_of(value: str | None) -> str:
    if not value:
        return ""
    parts = urlsplit(value.strip())
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def allowed_origins(request: Request) -> frozenset[str]:
    """Compute the origins allowed to drive the consent endpoint.

    Only deployment-side configuration counts: ``oauth.issuer_url`` and
    ``server.base_url``.  Nothing derived from the request (``base_url`` /
    ``Host``) is trusted — those are attacker-controlled on every hop that
    rewrites or preserves the ``Host`` header (reverse proxy, CDN origin
    fetch, tunnel, or any non-browser client), so using them would let a
    request certify its own origin.  ``server.cors_origins`` is deliberately
    excluded as well: it answers "which foreign origins may read responses",
    not "who is this site".

    An empty result means the deployment configured neither knob; the consent
    endpoint then fails closed (see :func:`verify_same_origin`).
    """
    config = getattr(getattr(request.app, "state", None), "config", None)
    oauth_cfg = getattr(config, "oauth", None)
    server_cfg = getattr(config, "server", None)

    origins: set[str] = set()
    for value in (
        getattr(oauth_cfg, "issuer_url", None),
        getattr(server_cfg, "base_url", None),
    ):
        origin = _origin_of(value if isinstance(value, str) else None)
        if origin:
            origins.add(origin)

    return frozenset(origins)


def _forbidden(error_code: str, message: str) -> ForbiddenError:
    error = ForbiddenError(message)
    error.error_code = error_code
    return error


def verify_same_origin(request: Request) -> str:
    """Reject cross-site consent submissions; returns the accepted origin."""
    allowed = allowed_origins(request)
    if not allowed:
        raise _forbidden(
            "CSRF_ORIGIN_UNCONFIGURED",
            "Consent origin cannot be verified: configure server.base_url "
            "or oauth.issuer_url",
        )

    raw = request.headers.get("origin") or request.headers.get("referer")
    if not raw:
        raise _forbidden(
            "CSRF_ORIGIN_MISSING",
            "Consent requires a same-origin Origin or Referer header",
        )

    origin = _origin_of(raw)
    if not origin or origin not in allowed:
        raise _forbidden(
            "CSRF_ORIGIN_REJECTED",
            "Cross-origin consent request rejected",
        )
    return origin


def peek_consent_csrf(
    request: Request,
    *,
    user: User,
    client_id: str | None = None,
    state: str | None = None,
) -> OAuthConsentPending:
    """Verify origin + ``X-CSRF-Token`` without consuming the pending row.

    Allows downstream parameter validation (e.g. governance conflict checks) to
    reject cleanly without burning a legitimate single-use CSRF token.
    """
    verify_same_origin(request)

    raw_token = (request.headers.get(CSRF_HEADER_NAME) or "").strip()
    if not raw_token:
        raise _forbidden("CSRF_INVALID", "Missing X-CSRF-Token header")

    store = get_oauth_store(request)
    pending = store.get_pending_consent_by_csrf(
        raw_token,
        user_id=user.id,
        client_id=client_id,
    )
    if pending is None:
        raise _forbidden("CSRF_INVALID", "Authorization session expired or already used")

    if state is not None and pending.state is not None and state != pending.state:
        raise _forbidden("CSRF_INVALID", "CSRF token does not match the pending request")

    return pending


def consume_consent_csrf(request: Request, pending: OAuthConsentPending) -> None:
    """Atomically consume a previously verified pending consent row."""
    store = get_oauth_store(request)
    if pending.id is None or not store.consume_pending_consent(
        int(pending.id), status=PENDING_STATUS_CONSUMED
    ):
        raise _forbidden("CSRF_INVALID", "Authorization session expired or already used")


def verify_consent_csrf(
    request: Request,
    *,
    user: User,
    client_id: str | None = None,
    state: str | None = None,
) -> OAuthConsentPending:
    """Verify origin + ``X-CSRF-Token`` and atomically consume the pending row."""
    pending = peek_consent_csrf(request, user=user, client_id=client_id, state=state)
    consume_consent_csrf(request, pending)
    return pending
