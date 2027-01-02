"""Share link business logic — create, verify, revoke, cookie management."""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, update
from sqlmodel import Session, select

from recteon.config import RecteonConfig
from recteon.exceptions import NotFoundError, ValidationError
from recteon.models import (
    Entry,
    EntryShare,
    ShareCreateResponse,
    ShareListResponse,
    ShareResponse,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import (
    SESSION_FULL_SCOPES,
    SHARE_COOKIE_BASE_PREFIX,
    Credential,
    CredentialKind,
    cookie_name_for,
    is_secure_cookie,
)
from recteon.security.grant_model import EntryShareAdapter, GrantLifecycle, GrantState
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.file_service import parse_expires_in

logger = logging.getLogger(__name__)

MAX_SHARES_PER_ENTRY = 50
PERMANENT_COOKIE_MAX_AGE = 8640000  # 100 days


def _fallback_credential(
    session: Session,
    user_id: int | None,
    *,
    is_admin: bool = False,
) -> Credential | None:
    if user_id is None:
        return None
    user = session.get(User, user_id)
    if user is None:
        user = User(
            id=user_id,
            username=f"user-{user_id}",
            password_hash="",
            is_active=True,
            is_admin=is_admin,
        )
    elif is_admin and not user.is_admin:
        user = User(
            id=user.id,
            username=user.username,
            password_hash=user.password_hash,
            is_active=user.is_active,
            is_admin=True,
        )
    return Credential(
        kind=CredentialKind.SESSION_JWT,
        material="",
        user_id=user.id,
        user=user,
        scopes=SESSION_FULL_SCOPES,
    )


class ShareService:
    """Business logic for share link operations."""

    def __init__(self, engine: Any, config: RecteonConfig | None = None):
        self.engine = engine
        self.config = config

    def create_share(
        self,
        slug: str,
        current_user_id: int,
        expires_in: str = "7d",
        max_views: int | None = None,
        pinned_version: int | None = None,
        confirm_exposure: bool = False,
        is_admin: bool = False,
        credential: Credential | None = None,
    ) -> ShareCreateResponse:
        if credential is not None:
            raise_for_decision(decide(credential, "share", None), ResourceKind.ENTRY)

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            cred = (
                credential
                if credential is not None
                else _fallback_credential(session, current_user_id, is_admin=is_admin)
            )
            decision = decide(cred, "share", Resource.for_entry(entry))
            raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            head_version = int(entry.head_version or 0)
            if pinned_version is None and head_version > 0:
                pinned_version = head_version

            if entry.is_public and (pinned_version is None or pinned_version == head_version):
                raise ValidationError("Public entries don't need share links")

            if entry.status == "archived":
                raise ValidationError("Cannot create share for archived entry")

            now = datetime.now(timezone.utc)
            if entry.expires_at:
                entry_exp = (
                    entry.expires_at.replace(tzinfo=timezone.utc)
                    if entry.expires_at.tzinfo is None
                    else entry.expires_at
                )
                if entry_exp <= now:
                    raise ValidationError("Cannot create share for expired entry")

            if pinned_version is not None:
                from recteon.models import EntryRevision

                rev = session.exec(
                    select(EntryRevision).where(
                        EntryRevision.entry_id == entry.id,
                        EntryRevision.version == pinned_version,
                    )
                ).first()
                if rev is None:
                    raise NotFoundError(
                        f"Revision v{pinned_version} not found for entry: {slug}"
                    )
                if entry.is_public and head_version > 0 and pinned_version < head_version:
                    from recteon.services.revision_resolver import load_revision_members

                    _, head_members = load_revision_members(session, entry, head_version)
                    _, target_members = load_revision_members(session, entry, pinned_version)
                    head_shas = {m.sha256 for m in head_members if m.sha256}
                    unpublished = [
                        m.path or m.filename
                        for m in target_members
                        if m.sha256 not in head_shas
                    ]
                    if unpublished and not confirm_exposure:
                        preview = ", ".join(sorted(unpublished)[:10])
                        raise ValidationError(
                            f"Sharing public entry revision v{pinned_version} exposes files "
                            f"not present in current head v{head_version}: {preview}. "
                            f"Pass confirm_exposure=true to confirm."
                        )

            active_count = session.exec(
                select(func.count())
                .select_from(EntryShare)
                .where(
                    EntryShare.entry_id == entry.id,
                    EntryShare.revoked_at.is_(None),
                )
            ).one()
            if active_count >= MAX_SHARES_PER_ENTRY:
                raise ValidationError(f"Maximum share links reached ({MAX_SHARES_PER_ENTRY})")

            token = secrets.token_urlsafe(12)
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            token_prefix = token[:8]

            expires_at = None
            if expires_in and expires_in.strip():
                try:
                    delta = parse_expires_in(expires_in)
                except ValueError as exc:
                    raise ValidationError(str(exc)) from exc
                if delta is not None:
                    expires_at = now + delta

            share = EntryShare(
                entry_id=entry.id,
                token_hash=token_hash,
                token_prefix=token_prefix,
                expires_at=expires_at,
                max_views=max_views,
                view_count=0,
                created_by=current_user_id,
                pinned_version=pinned_version,
            )
            session.add(share)
            session.commit()
            session.refresh(share)

            share_url = self._build_share_url(slug, token)

            return ShareCreateResponse(
                id=share.id,
                token_prefix=share.token_prefix,
                share_url=share_url,
                expires_at=share.expires_at,
                max_views=share.max_views,
                view_count=share.view_count,
                created_by=share.created_by,
                created_at=share.created_at,
                revoked_at=share.revoked_at,
                pinned_version=share.pinned_version,
            )

    def list_shares(
        self,
        slug: str,
        current_user_id: int,
        is_admin: bool = False,
        credential: Credential | None = None,
    ) -> ShareListResponse:
        if credential is not None:
            raise_for_decision(decide(credential, "share", None), ResourceKind.ENTRY)

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            cred = (
                credential
                if credential is not None
                else _fallback_credential(session, current_user_id, is_admin=is_admin)
            )
            decision = decide(cred, "share", Resource.for_entry(entry))
            raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            shares = session.exec(
                select(EntryShare)
                .where(EntryShare.entry_id == entry.id)
                .order_by(EntryShare.created_at.desc())
            ).all()

            share_responses = [
                ShareResponse(
                    id=s.id,
                    token_prefix=s.token_prefix,
                    expires_at=s.expires_at,
                    max_views=s.max_views,
                    view_count=s.view_count,
                    created_by=s.created_by,
                    created_at=s.created_at,
                    revoked_at=s.revoked_at,
                    pinned_version=s.pinned_version,
                )
                for s in shares
            ]

            return ShareListResponse(
                shares=share_responses,
                total=len(share_responses),
            )

    def revoke_shares(
        self,
        slug: str,
        current_user_id: int,
        share_ids: list[int],
        is_admin: bool = False,
        credential: Credential | None = None,
    ) -> int:
        if credential is not None:
            raise_for_decision(decide(credential, "share", None), ResourceKind.ENTRY)

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            cred = (
                credential
                if credential is not None
                else _fallback_credential(session, current_user_id, is_admin=is_admin)
            )
            decision = decide(cred, "share", Resource.for_entry(entry))
            raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            now = datetime.now(timezone.utc)
            shares_to_revoke = session.exec(
                select(EntryShare).where(
                    EntryShare.entry_id == entry.id,
                    EntryShare.id.in_(share_ids),
                    EntryShare.revoked_at.is_(None),
                )
            ).all()

            for s in shares_to_revoke:
                s.revoked_at = now
                session.add(s)

            session.commit()
            return len(shares_to_revoke)

    def peek_share_token(
        self,
        entry_id: int,
        token: str,
    ) -> EntryShare | None:
        """Validate a share token without incrementing view_count."""
        computed_hash = hashlib.sha256(token.encode()).hexdigest()

        with Session(self.engine) as session:
            share = session.exec(
                select(EntryShare).where(
                    EntryShare.token_hash == computed_hash,
                    EntryShare.revoked_at.is_(None),
                )
            ).first()

            if not share or share.entry_id != entry_id:
                return None

            if GrantLifecycle.check(EntryShareAdapter(share)) != GrantState.ACTIVE:
                return None

            return share

    def verify_share_token(
        self,
        entry_id: int,
        token: str,
    ) -> EntryShare | None:
        computed_hash = hashlib.sha256(token.encode()).hexdigest()

        with Session(self.engine) as session:
            share = session.exec(
                select(EntryShare).where(
                    EntryShare.token_hash == computed_hash,
                    EntryShare.revoked_at.is_(None),
                )
            ).first()

            if not share:
                return None

            if share.entry_id != entry_id:
                return None

            if GrantLifecycle.check(EntryShareAdapter(share)) != GrantState.ACTIVE:
                return None

            stmt = (
                update(EntryShare)
                .where(EntryShare.id == share.id, EntryShare.revoked_at.is_(None))
                .values(view_count=EntryShare.view_count + 1)
            )
            session.exec(stmt)
            session.commit()
            session.refresh(share)

            return share

    def verify_share_cookie(
        self,
        entry_id: int,
        token_prefix: str,
    ) -> EntryShare | None:
        with Session(self.engine) as session:
            share = session.exec(
                select(EntryShare).where(
                    EntryShare.entry_id == entry_id,
                    EntryShare.token_prefix == token_prefix,
                    EntryShare.revoked_at.is_(None),
                )
            ).first()

            if not share:
                return None

            if GrantLifecycle.check(EntryShareAdapter(share)) != GrantState.ACTIVE:
                return None

            return share

    def revoke_all_for_entry(self, entry_id: int, session: Session | None = None) -> int:
        def _do(s: Session) -> int:
            now = datetime.now(timezone.utc)
            active_shares = s.exec(
                select(EntryShare).where(
                    EntryShare.entry_id == entry_id,
                    EntryShare.revoked_at.is_(None),
                )
            ).all()
            for share in active_shares:
                share.revoked_at = now
                s.add(share)
            return len(active_shares)

        if session is not None:
            return _do(session)

        with Session(self.engine) as s:
            result = _do(s)
            s.commit()
            return result

    def _should_use_secure_cookie(
        self,
        *,
        is_secure: bool = False,
        request: Any | None = None,
    ) -> bool:
        if is_secure:
            return True
        if request is not None:
            return is_secure_cookie(request, self.config)
        if self.config is not None:
            return is_secure_cookie(None, self.config)
        return False

    def build_share_cookie_params(
        self,
        slug: str,
        token_prefix: str,
        expires_at: datetime | None,
        is_secure: bool = False,
        request: Any | None = None,
    ) -> dict:
        now = datetime.now(timezone.utc)
        if expires_at:
            share_exp = (
                expires_at.replace(tzinfo=timezone.utc) if expires_at.tzinfo is None else expires_at
            )
            max_age = int((share_exp - now).total_seconds())
            if max_age < 0:
                max_age = 0
        else:
            max_age = PERMANENT_COOKIE_MAX_AGE

        secure = self._should_use_secure_cookie(is_secure=is_secure, request=request)
        return {
            "key": cookie_name_for(f"{SHARE_COOKIE_BASE_PREFIX}{slug}", secure=secure),
            "value": token_prefix,
            "path": "/",
            "httponly": True,
            "samesite": "lax",
            "max_age": max_age,
            "secure": secure,
        }

    def clear_share_cookie_params(
        self,
        slug: str,
        *,
        is_secure: bool | None = None,
        request: Any | None = None,
    ) -> dict:
        if is_secure is None and request is None and self.config is None:
            secure = True
        else:
            secure = self._should_use_secure_cookie(
                is_secure=bool(is_secure),
                request=request,
            )
        return {
            "key": cookie_name_for(f"{SHARE_COOKIE_BASE_PREFIX}{slug}", secure=secure),
            "value": "",
            "path": "/",
            "httponly": True,
            "samesite": "lax",
            "secure": secure,
            "max_age": 0,
        }

    def _build_share_url(self, slug: str, token: str) -> str:
        base_url = self.config.build_view_url(slug) if self.config else f"/{slug}"
        return f"{base_url}?share={token}"
