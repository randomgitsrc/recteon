"""API Key management service — create, list, revoke, verify."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, select

from recteon.database import allocate_monotonic_id, get_engine
from recteon.exceptions import NotFoundError, ValidationError
from recteon.models import (
    API_KEY_PREFIX,
    ApiKey,
    ApiKeyCreateResponse,
    ApiKeyResponse,
    Team,
    User,
    hash_api_key,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import SESSION_FULL_SCOPES, Credential, CredentialKind
from recteon.security.credential_limit import GRANTABLE_SCOPES
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.file_service import parse_expires_in

logger = logging.getLogger(__name__)

MAX_ACTIVE_KEYS_PER_USER = 10


def get_apikey_service(app: Any) -> ApiKeyService:
    """Get or create ApiKeyService from app.state (singleton per app)."""
    if not hasattr(app.state, "apikey_service"):
        from recteon.config import RecteonConfig

        config = getattr(app.state, "config", None) or RecteonConfig()
        engine = getattr(app.state, "engine", None) or get_engine(config.db_path)
        app.state.apikey_service = ApiKeyService(engine=engine)
    return app.state.apikey_service


class ApiKeyService:
    """Business logic for API key management."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine

    def create_api_key(
        self,
        user_id: int,
        name: str,
        expires_in: str | None = None,
        scopes: list[str] | None = None,
        *,
        display_label: str | None = None,
        agent_key: str | None = None,
        client_type: str | None = None,
        notes: str | None = None,
        default_team_id: int | str | None = None,
        default_visibility: str | None = None,
        delete_policy: str | None = None,
    ) -> ApiKeyCreateResponse:
        """Create a new API key for a user.

        Returns the plaintext key only once. The stored hash cannot be reversed.
        """
        from recteon.services.origin_service import validate_and_normalize_governance

        scopes_str: str | None = None
        if scopes is not None:
            cleaned = [s.strip() for s in scopes]
            invalid = [s for s in cleaned if s not in GRANTABLE_SCOPES]
            if invalid:
                raise ValidationError(
                    f"Invalid API key scope(s): {', '.join(invalid)}. "
                    f"Allowed scopes: {', '.join(sorted(GRANTABLE_SCOPES))}"
                )
            scopes_str = ",".join(dict.fromkeys(cleaned))

        # Check active key limit
        active_count = self.count_active_keys(user_id)
        if active_count >= MAX_ACTIVE_KEYS_PER_USER:
            raise ValidationError(f"Maximum {MAX_ACTIVE_KEYS_PER_USER} active API keys per user")

        # Parse expiry
        expires_at = None
        if expires_in:
            delta = parse_expires_in(expires_in)
            if delta is not None:
                expires_at = datetime.now(timezone.utc) + delta

        # Generate key: rc_live_ + 24 bytes urlsafe random
        raw_key = API_KEY_PREFIX + secrets.token_urlsafe(24)
        key_prefix = raw_key[:12]
        key_hash = hash_api_key(raw_key)

        with Session(self.engine) as session:
            gov = validate_and_normalize_governance(
                session,
                user_id=user_id,
                display_label=display_label,
                agent_key=agent_key,
                client_type=client_type,
                notes=notes,
                default_team_id=default_team_id,
                default_visibility=default_visibility,
                delete_policy=delete_policy,
            )
            api_key = ApiKey(
                id=allocate_monotonic_id(session, "api_keys"),
                user_id=user_id,
                name=name,
                key_prefix=key_prefix,
                key_hash=key_hash,
                scopes=scopes_str,
                expires_at=expires_at,
                display_label=gov.get("display_label"),
                agent_key=gov.get("agent_key"),
                client_type=gov.get("client_type"),
                notes=gov.get("notes"),
                default_team_id=gov.get("default_team_id"),
                default_visibility=gov.get("default_visibility"),
                delete_policy=gov.get("delete_policy", "any"),
            )
            session.add(api_key)
            session.commit()
            session.refresh(api_key)
            return ApiKeyCreateResponse(
                id=api_key.id,
                name=name,
                key=raw_key,
                key_prefix=key_prefix,
                expires_at=expires_at,
                created_at=api_key.created_at,
                display_label=api_key.display_label,
                agent_key=api_key.agent_key,
                client_type=api_key.client_type,
                notes=api_key.notes,
                default_team_id=api_key.default_team_id,
                default_visibility=api_key.default_visibility,
                delete_policy=api_key.delete_policy or "any",
                scopes=[s for s in (api_key.scopes or "").split(",") if s]
                if api_key.scopes is not None
                else None,
            )

    def update_api_key(
        self,
        key_id: int,
        user_id: int,
        *,
        is_admin: bool = False,
        fields_set: set[str] | None = None,
        display_label: str | None = None,
        agent_key: str | None = None,
        client_type: str | None = None,
        notes: str | None = None,
        default_team_id: int | str | None = None,
        default_visibility: str | None = None,
        delete_policy: str | None = None,
    ) -> dict[str, Any]:
        """Update governance metadata/policies for an API key owned by user_id."""
        from recteon.exceptions import ForbiddenError
        from recteon.services.origin_service import (
            compute_credential_activity_stats,
            resolve_effective_credential_defaults,
            validate_and_normalize_governance,
        )

        with Session(self.engine) as session:
            api_key = session.get(ApiKey, key_id)
            if api_key is None:
                raise NotFoundError(f"API key not found: {key_id}")
            if api_key.user_id != user_id and not is_admin:
                raise ForbiddenError("Cannot modify another user's API key")

            updates = validate_and_normalize_governance(
                session,
                user_id=api_key.user_id,
                display_label=display_label,
                agent_key=agent_key,
                client_type=client_type,
                notes=notes,
                default_team_id=default_team_id,
                default_visibility=default_visibility,
                delete_policy=delete_policy,
                exclude_api_key_id=api_key.id,
                existing_default_team_id=api_key.default_team_id,
                existing_default_visibility=api_key.default_visibility,
                fields_set=fields_set,
            )
            for attr, val in updates.items():
                setattr(api_key, attr, val)
            session.add(api_key)
            session.commit()
            session.refresh(api_key)
            eff_vis, eff_tid = resolve_effective_credential_defaults(
                api_key.default_visibility,
                api_key.default_team_id,
                session=session,
                user_id=api_key.user_id,
            )
            eff_team = session.get(Team, eff_tid) if eff_tid is not None else None

            item = ApiKeyResponse(
                id=api_key.id,
                name=api_key.name,
                key_prefix=api_key.key_prefix,
                expires_at=api_key.expires_at,
                last_used_at=api_key.last_used_at,
                created_at=api_key.created_at,
            ).model_dump(mode="json")
            item.update(
                {
                    "display_label": api_key.display_label,
                    "agent_key": api_key.agent_key,
                    "client_type": api_key.client_type,
                    "notes": api_key.notes,
                    "default_team_id": eff_tid,
                    "default_team_slug": eff_team.slug if eff_team is not None else None,
                    "default_visibility": eff_vis,
                    "delete_policy": api_key.delete_policy or "any",
                    "last_tool_name": api_key.last_tool_name,
                    "scopes": [s for s in (api_key.scopes or "").split(",") if s]
                    if api_key.scopes is not None
                    else None,
                    "stats": compute_credential_activity_stats(
                        session, auth_type="api_key", credential_id=api_key.id
                    ),
                }
            )
            return item

    def list_api_keys(self, user_id: int) -> list[dict[str, Any]]:
        """List all API keys for a user (no secret, no hash), including governance & activity stats."""
        from recteon.services.origin_service import (
            compute_credential_activity_stats,
            resolve_effective_credential_defaults,
        )

        with Session(self.engine) as session:
            keys = session.exec(
                select(ApiKey).where(ApiKey.user_id == user_id).order_by(ApiKey.created_at.desc())
            ).all()
            items: list[dict[str, Any]] = []
            for k in keys:
                eff_vis, eff_tid = resolve_effective_credential_defaults(
                    k.default_visibility,
                    k.default_team_id,
                    session=session,
                    user_id=k.user_id,
                )
                eff_team = session.get(Team, eff_tid) if eff_tid is not None else None
                item = ApiKeyResponse(
                    id=k.id,
                    name=k.name,
                    key_prefix=k.key_prefix,
                    expires_at=k.expires_at,
                    last_used_at=k.last_used_at,
                    created_at=k.created_at,
                ).model_dump(mode="json")
                item.update(
                    {
                        "display_label": k.display_label,
                        "agent_key": k.agent_key,
                        "client_type": k.client_type,
                        "notes": k.notes,
                        "default_team_id": eff_tid,
                        "default_team_slug": eff_team.slug if eff_team is not None else None,
                        "default_visibility": eff_vis,
                        "delete_policy": k.delete_policy or "any",
                        "last_tool_name": k.last_tool_name,
                        "scopes": [s for s in (k.scopes or "").split(",") if s]
                        if k.scopes is not None
                        else None,
                        "stats": compute_credential_activity_stats(
                            session, auth_type="api_key", credential_id=k.id
                        ),
                    }
                )
                items.append(item)
            return items

    def count_active_keys(self, user_id: int) -> int:
        """Count active (non-expired) keys for a user."""
        now = datetime.now(timezone.utc)
        with Session(self.engine) as session:
            # Use naive UTC for SQLite comparison
            now_naive = now.replace(tzinfo=None)
            count = session.exec(
                select(func.count(ApiKey.id)).where(
                    ApiKey.user_id == user_id,
                    (ApiKey.expires_at.is_(None)) | (ApiKey.expires_at > now_naive),
                )
            ).one()
        return count

    def revoke_api_key(
        self,
        key_id: int,
        user_id: int,
        is_admin: bool = False,
        credential: Credential | None = None,
    ) -> None:
        """Revoke (delete) an API key. Only owner or admin can revoke."""
        with Session(self.engine) as session:
            api_key = session.exec(select(ApiKey).where(ApiKey.id == key_id)).first()

            if api_key is None:
                raise NotFoundError(f"API key not found: {key_id}")

            cred = credential
            if cred is None:
                db_user = session.get(User, user_id)
                if db_user is not None:
                    if is_admin and not db_user.is_admin:
                        user_obj = User(
                            id=db_user.id,
                            username=db_user.username,
                            password_hash=db_user.password_hash,
                            is_active=db_user.is_active,
                            is_admin=True,
                        )
                    else:
                        user_obj = db_user
                else:
                    user_obj = User(
                        id=user_id,
                        username=f"user-{user_id}",
                        password_hash="",
                        is_active=True,
                        is_admin=is_admin,
                    )
                cred = Credential(
                    kind=CredentialKind.SESSION_JWT,
                    material="",
                    user_id=user_obj.id,
                    user=user_obj,
                    scopes=SESSION_FULL_SCOPES,
                )

            decision = decide(cred, "forbidden", Resource.for_api_key(api_key))
            raise_for_decision(
                decision,
                ResourceKind.API_KEY,
                message="Cannot revoke another user's API key",
            )

            from recteon.models import UploadSession, UploadSessionStatus

            now_utc = datetime.now(timezone.utc)
            if api_key.id is not None:
                for us in session.exec(
                    select(UploadSession).where(
                        UploadSession.created_by == api_key.user_id,
                        UploadSession.credential_id == api_key.id,
                        UploadSession.status == UploadSessionStatus.ACTIVE.value,
                    )
                ).all():
                    us.status = UploadSessionStatus.REVOKED.value
                    us.revoked_at = now_utc
                    session.add(us)
            session.delete(api_key)
            session.commit()

    def cleanup_expired_keys(self, user_id: int) -> int:
        """Delete all expired keys for a user. Returns count deleted."""
        now = datetime.now(timezone.utc)
        now_naive = now.replace(tzinfo=None)
        with Session(self.engine) as session:
            expired = session.exec(
                select(ApiKey).where(
                    ApiKey.user_id == user_id,
                    ApiKey.expires_at.isnot(None),
                    ApiKey.expires_at <= now_naive,
                )
            ).all()
            count = len(expired)
            for k in expired:
                session.delete(k)
            session.commit()
        return count

    def verify_api_key(self, key_value: str) -> tuple[Any | None, ApiKey | None]:
        """Verify an API key value.

        Returns (User, ApiKey) if valid, (None, None) if not.
        """
        key_hash = hash_api_key(key_value)
        now = datetime.now(timezone.utc)

        with Session(self.engine) as session:
            api_key = session.exec(select(ApiKey).where(ApiKey.key_hash == key_hash)).first()

            if api_key is None:
                return None, None

            # Check expiry (handle offset-naive datetimes from SQLite)
            if api_key.expires_at:
                expires_at = api_key.expires_at
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at < now:
                    logger.warning(
                        "Expired API key used: prefix=%s, user_id=%s",
                        api_key.key_prefix,
                        api_key.user_id,
                    )
                    return None, None

            # Check bound user is active
            user = session.exec(select(User).where(User.id == api_key.user_id)).first()
            if user is None or not user.is_active:
                return None, None

            # Throttled last_used_at update (every 5 minutes)
            last_used = api_key.last_used_at
            if last_used and last_used.tzinfo is None:
                last_used = last_used.replace(tzinfo=timezone.utc)
            if last_used is None or (now - last_used).total_seconds() > 300:
                api_key.last_used_at = now.replace(tzinfo=None)
                session.add(api_key)

            # Flush pending update, then expunge both user and api_key before commit
            # so commit's expiry doesn't cause DetachedInstanceError for callers.
            session.flush()
            session.expunge(user)
            session.expunge(api_key)
            session.commit()
            return user, api_key
