"""Unified Grant protocol, lifecycle states, and EntryShare adapter."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from recteon.models import EntryShare


class GrantState(str, Enum):
    """Canonical lifecycle states for grant-class authorizations."""

    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"
    EXHAUSTED = "EXHAUSTED"


@runtime_checkable
class GrantProtocol(Protocol):
    """Read-only structural protocol shared by Grant implementations."""

    @property
    def scopes(self) -> frozenset[str]:
        """Granted coarse-grained scopes."""
        ...

    @property
    def granter_id(self) -> int | None:
        """User ID of the principal who issued the grant."""
        ...

    @property
    def resource_key(self) -> Any:
        """Closed resource key bound by this grant."""
        ...

    def is_expired(self) -> bool:
        """Return True if the grant has passed its expiration timestamp."""
        ...

    def is_exhausted(self) -> bool:
        """Return True if the grant has consumed its usage quota."""
        ...

    def is_revoked(self) -> bool:
        """Return True if the grant was explicitly revoked."""
        ...


class GrantLifecycle:
    """Single-source lifecycle state evaluator for any GrantProtocol."""

    @staticmethod
    def check(grant: GrantProtocol) -> GrantState:
        """Evaluate a grant's lifecycle state in deterministic precedence."""
        if grant.is_revoked():
            return GrantState.REVOKED
        if grant.is_expired():
            return GrantState.EXPIRED
        if grant.is_exhausted():
            return GrantState.EXHAUSTED
        return GrantState.ACTIVE


class EntryShareAdapter:
    """Read-only GrantProtocol adapter over the existing EntryShare table."""

    _SHARE_SCOPES: frozenset[str] = frozenset({"read"})

    def __init__(self, share: EntryShare) -> None:
        self._share = share

    @property
    def share(self) -> EntryShare:
        """Underlying EntryShare ORM model."""
        return self._share

    @property
    def scopes(self) -> frozenset[str]:
        """Share links grant read-only access to the target entry."""
        return self._SHARE_SCOPES

    @property
    def granter_id(self) -> int | None:
        """User ID that created the share link."""
        return self._share.created_by

    @property
    def resource_key(self) -> int:
        """Entry ID bound to this share link."""
        return self._share.entry_id

    def is_revoked(self) -> bool:
        """Return True when revoked_at is populated."""
        return self._share.revoked_at is not None

    def is_expired(self) -> bool:
        """Return True when expires_at is set and not strictly in the future."""
        expires_at = self._share.expires_at
        if expires_at is None:
            return False
        now = datetime.now(timezone.utc)
        exp_utc = (
            expires_at.replace(tzinfo=timezone.utc)
            if expires_at.tzinfo is None
            else expires_at
        )
        return exp_utc <= now

    def is_exhausted(self) -> bool:
        """Return True when max_views is configured and view_count reached it."""
        max_views = self._share.max_views
        if max_views is None:
            return False
        return self._share.view_count >= max_views
