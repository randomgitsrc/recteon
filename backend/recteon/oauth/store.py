"""Stateful OAuth 2.1 store and access token resolver for Recteon.

Implements persistence for OAuthClient, OAuthGrant, OAuthToken, and
OAuthConsentPending (all without SQL foreign keys per D1/BDD-28), along with
strict stateful access token verification for `at_` bearer tokens.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from authlib.oauth2.rfc6749.models import AuthorizationCodeMixin, ClientMixin, TokenMixin
from authlib.oauth2.rfc6749.util import list_to_scope, scope_to_list
from fastapi import Request
from jose import JWTError, jwt
from sqlalchemy import Engine, delete, update
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from recteon.auth import JWT_ALGORITHM, _load_or_generate_secret_key
from recteon.models import (
    OAuthClient,
    OAuthConsentPending,
    OAuthGrant,
    OAuthToken,
    User,
)
from recteon.security.credential import (
    OAUTH_TOKEN_PREFIX,
    Credential,
    CredentialKind,
    register_token_resolver,
)
from recteon.security.grant_model import GrantLifecycle, GrantState

DEFAULT_ACCESS_AUDIENCE = "recteon-api"
OAUTH_ACCESS_TOKEN_TYPE = "oauth_access"
REFRESH_TOKEN_PREFIX = "rt_"
AUTH_CODE_TTL_SECONDS = 600
CONSENT_PENDING_TTL_SECONDS = 600
DEFAULT_ACCESS_TOKEN_TTL_SECONDS = 3600
DEFAULT_REFRESH_TOKEN_TTL_SECONDS = 2_592_000

_SCOPE_SPLIT_RE = re.compile(r"[,\s]+")


def sha256_hex(value: str) -> str:
    """Return lowercase SHA-256 hex digest of a UTF-8 string."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def parse_scopes(raw: str | None) -> frozenset[str]:
    """Parse a space- or comma-delimited scope string into a frozenset."""
    if not raw:
        return frozenset()
    stripped = raw.strip()
    if not stripped:
        return frozenset()
    return frozenset(part for part in _SCOPE_SPLIT_RE.split(stripped) if part)


def normalize_scopes_str(raw: str | None) -> str:
    """Normalize a scope string into space-delimited unique tokens preserving order."""
    if not raw:
        return ""
    seen: list[str] = []
    for part in _SCOPE_SPLIT_RE.split(raw.strip()):
        if part and part not in seen:
            seen.append(part)
    return " ".join(seen)


def hash_client_secret(secret: str) -> str:
    """Hash a confidential client secret with SHA-256."""
    return sha256_hex(secret)


def verify_client_secret(secret: str, secret_hash: str | None) -> bool:
    """Verify a client secret against its stored hash in constant time."""
    if not secret or not secret_hash:
        return False
    if secret_hash.startswith("$2"):
        import bcrypt

        try:
            return bcrypt.checkpw(secret.encode("utf-8"), secret_hash.encode("utf-8"))
        except ValueError:
            return False
    candidate = sha256_hex(secret)
    return hmac.compare_digest(candidate, secret_hash)


def _to_utc_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_naive_utc(dt: datetime) -> datetime:
    return _to_utc_aware(dt).replace(tzinfo=None)


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _extract_user_id(user: Any) -> int | None:
    if user is None:
        return None
    if isinstance(user, int):
        return user
    return getattr(user, "id", None)


def derive_issuer(config: Any | None = None, request: Request | None = None) -> str:
    """Derive canonical OAuth issuer URL from config or request base_url."""
    if config is not None:
        oauth_cfg = getattr(config, "oauth", None)
        issuer_url = (getattr(oauth_cfg, "issuer_url", "") or "").strip().rstrip("/")
        if issuer_url:
            return issuer_url
        server_cfg = getattr(config, "server", None)
        base_url = (getattr(server_cfg, "base_url", "") or "").strip().rstrip("/")
        if base_url:
            return base_url
    if request is not None:
        return str(request.base_url).rstrip("/")
    return ""


def get_oauth_signing_secret(config: Any | None = None) -> str:
    """Return OAuth JWT signing secret, falling back to RecteonAuth secret key."""
    if config is not None:
        oauth_cfg = getattr(config, "oauth", None)
        signing_secret = (getattr(oauth_cfg, "signing_secret", "") or "").strip()
        if signing_secret:
            return signing_secret
        auth_cfg = getattr(config, "auth", None)
        auth_secret = (getattr(auth_cfg, "secret_key", "") or "")
        return _load_or_generate_secret_key(auth_secret)
    return _load_or_generate_secret_key("")


class OAuthGrantAdapter:
    """Read-only GrantProtocol adapter over the OAuthGrant table."""

    def __init__(self, grant: OAuthGrant) -> None:
        self._grant = grant

    @property
    def grant(self) -> OAuthGrant:
        return self._grant

    @property
    def scopes(self) -> frozenset[str]:
        return parse_scopes(self._grant.scopes)

    @property
    def granter_id(self) -> int | None:
        return self._grant.user_id

    @property
    def resource_key(self) -> str:
        return self._grant.client_id

    def is_revoked(self) -> bool:
        return self._grant.revoked_at is not None

    def is_expired(self) -> bool:
        expires_at = self._grant.expires_at
        if expires_at is None:
            return False
        return _to_utc_aware(expires_at) <= datetime.now(timezone.utc)

    def is_exhausted(self) -> bool:
        return False


class OAuthClientWrapper(ClientMixin):
    """Authlib ClientMixin adapter wrapping an OAuthClient ORM row."""

    def __init__(self, model: OAuthClient, *, allow_public_clients: bool = True) -> None:
        self.model = model
        self._allow_public_clients = allow_public_clients

    @property
    def client_id(self) -> str:
        return self.model.client_id

    @property
    def client_name(self) -> str:
        return self.model.client_name

    @property
    def scope(self) -> str:
        return self.model.scope

    @property
    def token_endpoint_auth_method(self) -> str:
        return self.model.token_endpoint_auth_method

    def get_client_id(self) -> str:
        return self.model.client_id

    def get_default_redirect_uri(self) -> str | None:
        uris = self.model.redirect_uris or []
        return uris[0] if uris else None

    def get_allowed_scope(self, scope: str | None) -> str | None:
        allowed = set(scope_to_list(self.model.scope or ""))
        if scope is None:
            return list_to_scope(scope_to_list(self.model.scope or ""))
        requested = scope_to_list(scope)
        if not requested:
            return ""
        if any(item not in allowed for item in requested):
            return None
        return list_to_scope(requested)

    def check_redirect_uri(self, redirect_uri: str) -> bool:
        return redirect_uri in (self.model.redirect_uris or [])

    def check_client_secret(self, client_secret: str) -> bool:
        return verify_client_secret(client_secret, self.model.client_secret_hash)

    def check_endpoint_auth_method(self, method: str, endpoint: str) -> bool:
        if endpoint == "token":
            if method == "none" and not self._allow_public_clients:
                return False
            return self.model.token_endpoint_auth_method == method
        return True

    def check_response_type(self, response_type: str) -> bool:
        return response_type in (self.model.response_types or ["code"])

    def check_grant_type(self, grant_type: str) -> bool:
        return grant_type in (self.model.grant_types or [])


class AuthorizationCodeRecord(AuthorizationCodeMixin):
    """In-memory representation of a stored single-use authorization code."""

    def __init__(
        self,
        *,
        pending_id: int,
        client_id: str,
        user_id: int,
        redirect_uri: str,
        scope: str,
        code_challenge: str | None,
        code_challenge_method: str | None,
        grant_id: int | None,
        expires_at: datetime,
        code_used_at: datetime | None = None,
        resource: str | None = None,
    ) -> None:
        self.pending_id = pending_id
        self.client_id = client_id
        self.user_id = user_id
        self.redirect_uri = redirect_uri
        self.scope = scope
        self.code_challenge = code_challenge
        self.code_challenge_method = code_challenge_method
        self.grant_id = grant_id
        self.expires_at = expires_at
        self.code_used_at = code_used_at
        self.resource = resource

    def get_redirect_uri(self) -> str:
        return self.redirect_uri

    def get_scope(self) -> str:
        return self.scope


class RefreshTokenRecord(TokenMixin):
    """Authlib TokenMixin adapter over a persisted OAuthToken refresh record."""

    def __init__(
        self,
        *,
        token_id: int,
        grant_id: int,
        user_id: int,
        client_id: str,
        scope: str,
        expires_at: datetime | None,
        revoked_at: datetime | None,
        expires_in: int,
        store: OAuthStore,
        resource: str | None = None,
    ) -> None:
        self.token_id = token_id
        self.grant_id = grant_id
        self.user_id = user_id
        self.client_id = client_id
        self.scope = scope
        self.expires_at = expires_at
        self.revoked_at = revoked_at
        self.expires_in = expires_in
        self._store = store
        self.resource = resource

    def check_client(self, client: ClientMixin) -> bool:
        return self.client_id == client.get_client_id()

    def get_scope(self) -> str:
        return self.scope

    def get_expires_in(self) -> int:
        return self.expires_in

    def is_expired(self) -> bool:
        if self.expires_at is None:
            return False
        return _to_utc_aware(self.expires_at) <= datetime.now(timezone.utc)

    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    def get_user(self) -> User | None:
        return self._store.authenticate_user(self.user_id)

    def get_client(self) -> OAuthClientWrapper | None:
        return self._store.query_client(self.client_id)


class OAuthStore:
    """Stateful SQLModel store for OAuth 2.1 Authorization Server operations."""

    def __init__(self, engine: Engine, config: Any | None = None) -> None:
        self.engine = engine
        self.config = config

    @property
    def allow_public_clients(self) -> bool:
        oauth_cfg = getattr(self.config, "oauth", None) if self.config is not None else None
        return bool(getattr(oauth_cfg, "allow_public_clients", False))

    @property
    def access_token_ttl(self) -> int:
        oauth_cfg = getattr(self.config, "oauth", None) if self.config is not None else None
        return int(getattr(oauth_cfg, "access_token_ttl_seconds", DEFAULT_ACCESS_TOKEN_TTL_SECONDS))

    @property
    def refresh_token_rotation(self) -> str:
        oauth_cfg = getattr(self.config, "oauth", None) if self.config is not None else None
        return str(getattr(oauth_cfg, "refresh_token_rotation", "rotate") or "rotate")

    @property
    def refresh_token_ttl(self) -> int:
        oauth_cfg = getattr(self.config, "oauth", None) if self.config is not None else None
        return int(getattr(oauth_cfg, "refresh_token_ttl_seconds", DEFAULT_REFRESH_TOKEN_TTL_SECONDS))

    def query_client(self, client_id: str) -> OAuthClientWrapper | None:
        if not client_id:
            return None
        with Session(self.engine) as session:
            client = session.exec(
                select(OAuthClient).where(OAuthClient.client_id == client_id)
            ).first()
            if client is None or not client.is_active or client.revoked_at is not None:
                return None
            session.expunge(client)
        return OAuthClientWrapper(client, allow_public_clients=self.allow_public_clients)

    def get_client_model(self, client_id: str) -> OAuthClient | None:
        with Session(self.engine) as session:
            client = session.exec(
                select(OAuthClient).where(OAuthClient.client_id == client_id)
            ).first()
            if client is not None:
                session.expunge(client)
            return client

    def list_clients(self) -> list[OAuthClient]:
        with Session(self.engine) as session:
            clients = list(session.exec(select(OAuthClient)).all())
            for client in clients:
                session.expunge(client)
            return clients

    def create_or_update_client(
        self,
        *,
        client_id: str,
        client_name: str,
        redirect_uris: list[str],
        grant_types: list[str] | None = None,
        response_types: list[str] | None = None,
        token_endpoint_auth_method: str = "none",
        scope: str = "read write",
        client_secret: str | None = None,
        user_id: int | None = None,
    ) -> tuple[OAuthClient, bool]:
        """Create or idempotently return/update an OAuthClient.

        Returns (client, created) where created is True for newly inserted rows.
        """
        secret_hash = hash_client_secret(client_secret) if client_secret else None
        with Session(self.engine) as session:
            existing = session.exec(
                select(OAuthClient).where(OAuthClient.client_id == client_id)
            ).first()
            if existing is not None:
                session.expunge(existing)
                return existing, False

            client = OAuthClient(
                client_id=client_id,
                client_name=client_name,
                client_secret_hash=secret_hash,
                redirect_uris=list(redirect_uris),
                grant_types=list(grant_types or ["authorization_code", "refresh_token"]),
                response_types=list(response_types or ["code"]),
                token_endpoint_auth_method=token_endpoint_auth_method,
                scope=normalize_scopes_str(scope) or "read write",
                user_id=user_id,
                is_active=True,
            )
            session.add(client)
            session.commit()
            session.refresh(client)
            session.expunge(client)
            return client, True

    def revoke_client(self, client_id: str) -> bool:
        """Disable a client and revoke all grants and tokens issued to it."""
        now = _now_naive_utc()
        with Session(self.engine) as session:
            client = session.exec(
                select(OAuthClient).where(OAuthClient.client_id == client_id)
            ).first()
            if client is None:
                return False
            client.is_active = False
            client.revoked_at = now
            client.updated_at = now
            session.add(client)

            session.exec(
                update(OAuthGrant)
                .where(OAuthGrant.client_id == client_id, OAuthGrant.revoked_at.is_(None))
                .values(revoked_at=now, updated_at=now)
            )
            grant_ids = [
                g.id
                for g in session.exec(
                    select(OAuthGrant).where(OAuthGrant.client_id == client_id)
                ).all()
                if g.id is not None
            ]
            if grant_ids:
                session.exec(
                    update(OAuthToken)
                    .where(OAuthToken.grant_id.in_(grant_ids), OAuthToken.revoked_at.is_(None))
                    .values(revoked_at=now)
                )
            session.exec(
                update(OAuthToken)
                .where(OAuthToken.client_id == client_id, OAuthToken.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            session.commit()
            return True

    def create_pending_consent(
        self,
        *,
        user_id: int,
        client_id: str,
        redirect_uri: str,
        scope: str,
        state: str | None,
        code_challenge: str | None,
        code_challenge_method: str | None,
        resource: str | None = None,
        ttl_seconds: int = CONSENT_PENDING_TTL_SECONDS,
    ) -> tuple[OAuthConsentPending, str]:
        """Create a pending consent row and return (row, raw_csrf_token)."""
        raw_csrf = secrets.token_urlsafe(32)
        now = _now_naive_utc()
        pending = OAuthConsentPending(
            user_id=user_id,
            client_id=client_id,
            redirect_uri=redirect_uri,
            scope=normalize_scopes_str(scope),
            resource=resource,
            state=state,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            csrf_token_hash=sha256_hex(raw_csrf),
            status="pending",
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
        with Session(self.engine) as session:
            # Opportunistic hygiene: drop rows that can never be redeemed again.
            #
            # The predicate must NOT use `consumed_at`: an *approved but not yet
            # exchanged* authorization code lives on in that same row with
            # `consumed_at` already set (the CSRF token is consumed at approval
            # time) and `expires_at` pushed out to the code TTL. Deleting on
            # `consumed_at` would let any user who merely opens a consent page
            # wipe every other user's live authorization codes (security review
            # high-3, reproduced 3/3).
            #
            # Safe to delete only when the row is past its own deadline or its
            # authorization code has already been redeemed exactly once.
            session.exec(
                delete(OAuthConsentPending).where(
                    (OAuthConsentPending.expires_at < now)
                    | (OAuthConsentPending.code_used_at.is_not(None))
                )
            )
            session.add(pending)
            session.commit()
            session.refresh(pending)
            session.expunge(pending)
        return pending, raw_csrf

    def get_pending_consent_by_csrf(
        self,
        raw_csrf_token: str,
        *,
        user_id: int | None = None,
        client_id: str | None = None,
    ) -> OAuthConsentPending | None:
        if not raw_csrf_token:
            return None
        csrf_hash = sha256_hex(raw_csrf_token)
        with Session(self.engine) as session:
            pending = session.exec(
                select(OAuthConsentPending).where(
                    OAuthConsentPending.csrf_token_hash == csrf_hash
                )
            ).first()
            if pending is None:
                return None
            if pending.status != "pending" or pending.consumed_at is not None:
                return None
            if _to_utc_aware(pending.expires_at) <= datetime.now(timezone.utc):
                return None
            if user_id is not None and pending.user_id != user_id:
                return None
            if client_id is not None and pending.client_id != client_id:
                return None
            session.expunge(pending)
            return pending

    def consume_pending_consent(
        self,
        pending_id: int,
        *,
        status: str,
        grant_id: int | None = None,
    ) -> bool:
        """Atomically mark a pending consent row as consumed (single-use CSRF)."""
        now = _now_naive_utc()
        with Session(self.engine) as session:
            values: dict[str, Any] = {"status": status, "consumed_at": now}
            if grant_id is not None:
                values["grant_id"] = grant_id
            result = session.exec(
                update(OAuthConsentPending)
                .where(
                    OAuthConsentPending.id == pending_id,
                    OAuthConsentPending.status == "pending",
                    OAuthConsentPending.consumed_at.is_(None),
                )
                .values(**values)
            )
            session.commit()
            return bool(result.rowcount and result.rowcount == 1)

    def create_or_reuse_grant(self, user_id: int, client_id: str, scopes: str) -> OAuthGrant:
        """Create a new active grant or reuse/update an existing active grant for (user, client)."""
        normalized = normalize_scopes_str(scopes)
        now = _now_naive_utc()
        with Session(self.engine) as session:
            existing_grants = session.exec(
                select(OAuthGrant).where(
                    OAuthGrant.user_id == user_id,
                    OAuthGrant.client_id == client_id,
                    OAuthGrant.revoked_at.is_(None),
                )
            ).all()
            for candidate in existing_grants:
                if candidate.expires_at is None or _to_utc_aware(candidate.expires_at) > datetime.now(timezone.utc):
                    merged = parse_scopes(candidate.scopes) | parse_scopes(normalized)
                    candidate.scopes = " ".join(sorted(merged))
                    candidate.updated_at = now
                    session.add(candidate)
                    session.commit()
                    session.refresh(candidate)
                    session.expunge(candidate)
                    return candidate

            grant = OAuthGrant(
                user_id=user_id,
                client_id=client_id,
                scopes=normalized,
            )
            session.add(grant)
            session.commit()
            session.refresh(grant)
            session.expunge(grant)
            return grant

    def get_active_grant(self, user_id: int, client_id: str) -> OAuthGrant | None:
        with Session(self.engine) as session:
            grants = session.exec(
                select(OAuthGrant).where(
                    OAuthGrant.user_id == user_id,
                    OAuthGrant.client_id == client_id,
                    OAuthGrant.revoked_at.is_(None),
                )
            ).all()
            for grant in grants:
                if GrantLifecycle.check(OAuthGrantAdapter(grant)) is GrantState.ACTIVE:
                    session.expunge(grant)
                    return grant
            return None

    def list_user_grants(self, user_id: int) -> list[OAuthGrant]:
        with Session(self.engine) as session:
            grants = session.exec(
                select(OAuthGrant).where(
                    OAuthGrant.user_id == user_id,
                    OAuthGrant.revoked_at.is_(None),
                )
            ).all()
            active: list[OAuthGrant] = []
            for grant in grants:
                if GrantLifecycle.check(OAuthGrantAdapter(grant)) is GrantState.ACTIVE:
                    session.expunge(grant)
                    active.append(grant)
            return active

    def revoke_grant(self, grant_id: int, user_id: int | None = None) -> bool:
        """Revoke a grant and all tokens under it immediately."""
        now = _now_naive_utc()
        with Session(self.engine) as session:
            grant = session.exec(select(OAuthGrant).where(OAuthGrant.id == grant_id)).first()
            if grant is None:
                return False
            if user_id is not None and grant.user_id != user_id:
                return False
            if grant.revoked_at is None:
                grant.revoked_at = now
                grant.updated_at = now
                session.add(grant)
            session.exec(
                update(OAuthToken)
                .where(OAuthToken.grant_id == grant_id, OAuthToken.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            session.commit()
            return True

    def revoke_grant_chain(self, grant_id: int) -> None:
        """Revoke the entire grant and every token in its rotation chain."""
        self.revoke_grant(grant_id, user_id=None)

    def save_authorization_code(self, code: str, request: Any) -> OAuthConsentPending:
        """Persist a single-use authorization code hash with PKCE parameters."""
        code_hash = sha256_hex(code)
        now = _now_naive_utc()
        expires_at = now + timedelta(seconds=AUTH_CODE_TTL_SECONDS)

        payload_data = request.payload.data if getattr(request, "payload", None) else {}
        client_id = request.client.get_client_id()
        user_id = _extract_user_id(getattr(request, "user", None))
        redirect_uri = getattr(request.payload, "redirect_uri", None) or request.client.get_default_redirect_uri() or ""
        scope = normalize_scopes_str(getattr(request, "scope", None) or "")
        code_challenge = payload_data.get("code_challenge")
        code_challenge_method = payload_data.get("code_challenge_method")
        grant_id = getattr(request, "grant_id", None)
        pending_id = getattr(request, "consent_pending_id", None)

        with Session(self.engine) as session:
            if pending_id is not None:
                row = session.exec(
                    select(OAuthConsentPending).where(OAuthConsentPending.id == pending_id)
                ).first()
                if row is not None:
                    row.auth_code_hash = code_hash
                    row.grant_id = grant_id
                    row.expires_at = expires_at
                    row.status = "approved"
                    if row.consumed_at is None:
                        row.consumed_at = now
                    session.add(row)
                    session.commit()
                    session.refresh(row)
                    session.expunge(row)
                    return row

            row = OAuthConsentPending(
                user_id=user_id,
                client_id=client_id,
                redirect_uri=redirect_uri,
                scope=scope,
                resource=payload_data.get("resource"),
                state=payload_data.get("state"),
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                csrf_token_hash=sha256_hex(secrets.token_urlsafe(32)),
                status="approved",
                auth_code_hash=code_hash,
                grant_id=grant_id,
                expires_at=expires_at,
                consumed_at=now,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            session.expunge(row)
            return row

    def query_authorization_code(self, code: str, client: ClientMixin) -> AuthorizationCodeRecord | None:
        if not code:
            return None
        code_hash = sha256_hex(code)
        with Session(self.engine) as session:
            row = session.exec(
                select(OAuthConsentPending).where(
                    OAuthConsentPending.auth_code_hash == code_hash,
                    OAuthConsentPending.client_id == client.get_client_id(),
                )
            ).first()
            if row is None:
                return None
            if row.status != "approved":
                return None
            if row.code_used_at is not None:
                return None
            if _to_utc_aware(row.expires_at) <= datetime.now(timezone.utc):
                return None
            if row.user_id is None or row.id is None:
                return None
            return AuthorizationCodeRecord(
                pending_id=row.id,
                client_id=row.client_id,
                user_id=row.user_id,
                redirect_uri=row.redirect_uri,
                scope=row.scope,
                code_challenge=row.code_challenge,
                code_challenge_method=row.code_challenge_method,
                grant_id=row.grant_id,
                expires_at=row.expires_at,
                code_used_at=row.code_used_at,
                resource=row.resource,
            )

    def consume_authorization_code(self, auth_code: AuthorizationCodeRecord) -> bool:
        """Atomically mark an authorization code as used (returns False if already consumed)."""
        now = _now_naive_utc()
        with Session(self.engine) as session:
            result = session.exec(
                update(OAuthConsentPending)
                .where(
                    OAuthConsentPending.id == auth_code.pending_id,
                    OAuthConsentPending.code_used_at.is_(None),
                )
                .values(code_used_at=now)
            )
            session.commit()
            return bool(result.rowcount and result.rowcount == 1)

    def authenticate_user(self, user_id: int | None) -> User | None:
        if user_id is None:
            return None
        with Session(self.engine) as session:
            user = session.exec(select(User).where(User.id == user_id)).first()
            if user is None or not user.is_active:
                return None
            session.expunge(user)
            return user

    def generate_access_token(
        self,
        *,
        client: Any,
        user: Any,
        scope: str | None,
        expires_in: int | None = None,
        issuer: str | None = None,
        audience: str = DEFAULT_ACCESS_AUDIENCE,
        credential_id: int | None = None,
        client_type: str | None = None,
    ) -> str:
        """Mint a signed `at_` JWT access token with unique jti and strict claims."""
        user_id = _extract_user_id(user)
        if user_id is None:
            raise ValueError("Cannot generate access token without user_id")

        ttl = expires_in if expires_in is not None else self.access_token_ttl
        now = datetime.now(timezone.utc)
        exp = now + timedelta(seconds=ttl)
        resolved_issuer = (issuer or derive_issuer(self.config) or "").rstrip("/")
        secret = get_oauth_signing_secret(self.config)

        payload: dict[str, Any] = {
            "sub": str(user_id),
            "aud": audience,
            "iss": resolved_issuer,
            "iat": now,
            "exp": exp,
            "jti": secrets.token_urlsafe(16),
            "typ": OAUTH_ACCESS_TOKEN_TYPE,
            "scope": normalize_scopes_str(scope),
            "client_id": client.get_client_id() if hasattr(client, "get_client_id") else str(client),
        }
        if credential_id is not None:
            payload["cid"] = credential_id
        if client_type:
            payload["ctype"] = client_type
        encoded = jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)
        return f"{OAUTH_TOKEN_PREFIX}{encoded}"

    def generate_refresh_token(self) -> str:
        """Generate an opaque high-entropy refresh token."""
        return f"{REFRESH_TOKEN_PREFIX}{secrets.token_urlsafe(48)}"

    def save_token(self, token_dict: dict[str, Any], request: Any) -> None:
        """Persist generated access and optional refresh token rows bound to an OAuthGrant."""
        user_id = _extract_user_id(getattr(request, "user", None))
        client = getattr(request, "client", None)
        client_id = client.get_client_id() if client is not None else None
        if user_id is None or not client_id:
            raise ValueError("save_token requires both user and client")

        scope_str = normalize_scopes_str(token_dict.get("scope"))
        grant_id = getattr(request, "grant_id", None)
        parent_token_id = getattr(request, "parent_token_id", None)
        resource = getattr(request, "resource", None)
        persist_refresh = bool(getattr(request, "persist_refresh_token", True))
        now = _now_naive_utc()

        if grant_id is None:
            grant = self.create_or_reuse_grant(user_id, client_id, scope_str)
            grant_id = grant.id

        access_ttl = int(token_dict.get("expires_in") or self.access_token_ttl)
        access_raw = token_dict["access_token"]
        access_row = OAuthToken(
            grant_id=grant_id,
            user_id=user_id,
            client_id=client_id,
            token_hash=sha256_hex(access_raw),
            token_type="access",
            scope=scope_str,
            resource=resource,
            parent_token_id=parent_token_id,
            expires_at=now + timedelta(seconds=access_ttl),
        )

        with Session(self.engine) as session:
            session.add(access_row)
            refresh_raw = token_dict.get("refresh_token")
            if refresh_raw and persist_refresh:
                refresh_row = OAuthToken(
                    grant_id=grant_id,
                    user_id=user_id,
                    client_id=client_id,
                    token_hash=sha256_hex(refresh_raw),
                    token_type="refresh",
                    scope=scope_str,
                    resource=resource,
                    parent_token_id=parent_token_id,
                    expires_at=now + timedelta(seconds=self.refresh_token_ttl),
                )
                session.add(refresh_row)
            session.commit()

    def authenticate_refresh_token(self, raw_refresh_token: str) -> RefreshTokenRecord | None:
        """Validate a refresh token; revoke the entire grant chain on replay of a revoked token."""
        if not raw_refresh_token:
            return None
        token_hash = sha256_hex(raw_refresh_token)
        with Session(self.engine) as session:
            token_row = session.exec(
                select(OAuthToken).where(
                    OAuthToken.token_hash == token_hash,
                    OAuthToken.token_type == "refresh",
                )
            ).first()
            if token_row is None:
                return None

            if token_row.revoked_at is not None:
                if token_row.grant_id is not None:
                    self.revoke_grant_chain(token_row.grant_id)
                return None

            if token_row.expires_at is not None and _to_utc_aware(token_row.expires_at) <= datetime.now(timezone.utc):
                return None

            if token_row.grant_id is None:
                return None

            grant_row = session.exec(
                select(OAuthGrant).where(OAuthGrant.id == token_row.grant_id)
            ).first()
            if grant_row is None or GrantLifecycle.check(OAuthGrantAdapter(grant_row)) is not GrantState.ACTIVE:
                return None

            if grant_row.user_id is None:
                return None

            client_id = token_row.client_id or grant_row.client_id
            client_row = session.exec(
                select(OAuthClient).where(OAuthClient.client_id == client_id)
            ).first()
            if client_row is None or not client_row.is_active or client_row.revoked_at is not None:
                return None

            user_row = session.exec(select(User).where(User.id == grant_row.user_id)).first()
            if user_row is None or not user_row.is_active:
                return None

            scope = token_row.scope if token_row.scope is not None else (grant_row.scopes or "")
            if token_row.id is None:
                return None
            return RefreshTokenRecord(
                token_id=token_row.id,
                grant_id=grant_row.id,
                user_id=grant_row.user_id,
                client_id=client_id,
                scope=scope,
                expires_at=token_row.expires_at,
                revoked_at=token_row.revoked_at,
                expires_in=self.access_token_ttl,
                store=self,
                resource=token_row.resource,
            )

    def revoke_refresh_token(self, token_record: RefreshTokenRecord) -> bool:
        """Atomically mark a refresh token revoked during rotation; revoke chain on race."""
        now = _now_naive_utc()
        with Session(self.engine) as session:
            result = session.exec(
                update(OAuthToken)
                .where(
                    OAuthToken.id == token_record.token_id,
                    OAuthToken.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            session.commit()
            if not (result.rowcount and result.rowcount == 1):
                self.revoke_grant_chain(token_record.grant_id)
                return False
            return True

    def extend_refresh_token(self, token_record: RefreshTokenRecord) -> bool:
        """Extend an active refresh token's lifetime in place (Gemini persistent mode)."""
        now = _now_naive_utc()
        new_expiry = now + timedelta(seconds=self.refresh_token_ttl)
        with Session(self.engine) as session:
            result = session.exec(
                update(OAuthToken)
                .where(
                    OAuthToken.id == token_record.token_id,
                    OAuthToken.revoked_at.is_(None),
                )
                .values(expires_at=new_expiry)
            )
            session.commit()
            return bool(result.rowcount and result.rowcount == 1)

    def query_token_for_revocation(
        self, token_string: str, token_type_hint: str | None = None
    ) -> OAuthToken | None:
        if not token_string:
            return None
        token_hash = sha256_hex(token_string)
        with Session(self.engine) as session:
            stmt = select(OAuthToken).where(OAuthToken.token_hash == token_hash)
            if token_type_hint == "access_token":
                stmt = stmt.where(OAuthToken.token_type == "access")
            elif token_type_hint == "refresh_token":
                stmt = stmt.where(OAuthToken.token_type == "refresh")
            row = session.exec(stmt).first()
            if row is not None:
                session.expunge(row)
            return row

    def revoke_single_token(self, token_row: OAuthToken) -> None:
        now = _now_naive_utc()
        with Session(self.engine) as session:
            db_row = session.exec(select(OAuthToken).where(OAuthToken.id == token_row.id)).first()
            if db_row is None:
                return
            if db_row.revoked_at is None:
                db_row.revoked_at = now
                session.add(db_row)
            if db_row.token_type == "refresh" and db_row.grant_id is not None:
                session.exec(
                    update(OAuthToken)
                    .where(
                        OAuthToken.grant_id == db_row.grant_id,
                        OAuthToken.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
            session.commit()


def _extract_engine_and_config(
    request_or_engine: Request | Engine,
    config: Any | None,
) -> tuple[Engine | None, Any | None, Request | None]:
    if isinstance(request_or_engine, Engine):
        return request_or_engine, config, None
    request = request_or_engine
    app = getattr(request, "app", None)
    state = getattr(app, "state", None) if app is not None else None
    engine = getattr(state, "engine", None) if state is not None else None
    resolved_config = config if config is not None else (getattr(state, "config", None) if state is not None else None)
    return engine, resolved_config, request


def resolve_access_token(
    request_or_engine: Request | Engine,
    raw_token: str,
    *,
    expected_aud: str | None = DEFAULT_ACCESS_AUDIENCE,
    expected_iss: str | None = None,
    config: Any | None = None,
) -> Credential | None:
    """Strictly verify an `at_` OAuth access token (signature, exp, aud, iss, DB state, scope intersection).

    Returns a populated Credential(kind=OAUTH_ACCESS_TOKEN) on success, or None on any failure.
    Never downgrades invalid tokens to anonymous.
    """
    if not raw_token or not isinstance(raw_token, str) or not raw_token.startswith(OAUTH_TOKEN_PREFIX):
        return None

    jwt_part = raw_token[len(OAUTH_TOKEN_PREFIX) :]
    if not jwt_part:
        return None

    engine, resolved_config, request = _extract_engine_and_config(request_or_engine, config)
    if engine is None:
        return None

    if resolved_config is not None:
        oauth_cfg = getattr(resolved_config, "oauth", None)
        if oauth_cfg is not None and not getattr(oauth_cfg, "enabled", False):
            return None

    secret = get_oauth_signing_secret(resolved_config)
    try:
        payload = jwt.decode(
            jwt_part,
            secret,
            algorithms=[JWT_ALGORITHM],
            options={
                "verify_aud": False,
                "verify_iss": False,
                "verify_exp": True,
                "require_exp": True,
            },
        )
    except (JWTError, ValueError):
        return None

    token_typ = payload.get("typ")
    if token_typ is not None and token_typ != OAUTH_ACCESS_TOKEN_TYPE:
        return None

    target_aud = DEFAULT_ACCESS_AUDIENCE if expected_aud is None else expected_aud
    if payload.get("aud") != target_aud:
        return None

    target_iss = expected_iss if expected_iss is not None else derive_issuer(resolved_config, request)
    if target_iss:
        iss_claim = payload.get("iss")
        if not isinstance(iss_claim, str) or iss_claim.rstrip("/") != target_iss.rstrip("/"):
            return None

    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        return None

    now_utc = datetime.now(timezone.utc)
    token_hash = sha256_hex(raw_token)

    try:
        with Session(engine) as session:
            token_row = session.exec(
                select(OAuthToken).where(OAuthToken.token_hash == token_hash)
            ).first()
            if token_row is None:
                return None
            if token_row.token_type != "access" or token_row.revoked_at is not None:
                return None
            if token_row.expires_at is not None and _to_utc_aware(token_row.expires_at) <= now_utc:
                return None
            if token_row.grant_id is None:
                return None

            grant_row = session.exec(
                select(OAuthGrant).where(OAuthGrant.id == token_row.grant_id)
            ).first()
            if grant_row is None:
                return None
            if GrantLifecycle.check(OAuthGrantAdapter(grant_row)) is not GrantState.ACTIVE:
                return None
            if grant_row.user_id is None or grant_row.user_id != user_id:
                return None

            cid_claim = payload.get("cid")
            if cid_claim is not None:
                try:
                    if int(cid_claim) != grant_row.id:
                        return None
                except (TypeError, ValueError):
                    return None

            client_row = session.exec(
                select(OAuthClient).where(OAuthClient.client_id == grant_row.client_id)
            ).first()
            if client_row is None or not client_row.is_active or client_row.revoked_at is not None:
                return None

            user_row = session.exec(select(User).where(User.id == user_id)).first()
            if user_row is None or not user_row.is_active:
                return None
            if (
                token_row.created_at is not None
                and user_row.created_at is not None
                and _to_utc_aware(token_row.created_at)
                < _to_utc_aware(user_row.created_at) - timedelta(seconds=5)
            ):
                return None

            jwt_scope_claim = payload.get("scope")
            if grant_row.scopes is None or jwt_scope_claim is None:
                effective_scopes: frozenset[str] | None = None
            else:
                grant_scopes = parse_scopes(grant_row.scopes)
                jwt_scopes = (
                    parse_scopes(jwt_scope_claim)
                    if isinstance(jwt_scope_claim, str)
                    else frozenset()
                )
                intersected = grant_scopes & jwt_scopes
                if token_row.scope is not None:
                    intersected = intersected & parse_scopes(token_row.scope)
                effective_scopes = intersected

            ctype_claim = payload.get("ctype")
            resolved_client_type = grant_row.client_type or (
                ctype_claim if isinstance(ctype_claim, str) and ctype_claim.strip() else None
            )

            session.expunge(user_row)
            return Credential(
                kind=CredentialKind.OAUTH_ACCESS_TOKEN,
                material=raw_token,
                user_id=user_row.id,
                user=user_row,
                grant_id=grant_row.id,
                scopes=effective_scopes,
                credential_id=grant_row.id,
                auth_type="oauth",
                agent_key=grant_row.agent_key,
                display_label=grant_row.display_label,
                client_type=resolved_client_type,
                client_name=client_row.client_name,
                default_team_id=grant_row.default_team_id,
                default_visibility=grant_row.default_visibility,
                delete_policy=grant_row.delete_policy or "any",
            )
    except OperationalError:
        return None


def register_oauth_token_resolver() -> None:
    """Register resolve_access_token for CredentialKind.OAUTH_ACCESS_TOKEN."""
    register_token_resolver(CredentialKind.OAUTH_ACCESS_TOKEN, resolve_access_token)


register_oauth_token_resolver()
