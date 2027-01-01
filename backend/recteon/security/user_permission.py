"""L3 User-level permission evaluation (account capability and authorization scope)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from recteon.security.credential import Credential
from recteon.security.credential_limit import ACTION_TO_SCOPE, ANONYMOUS_BASE_ACTIONS

USER_ACTIONS: frozenset[str] = frozenset(ACTION_TO_SCOPE.keys()) | frozenset({"account"})
ANONYMOUS_ACTIONS: frozenset[str] = ANONYMOUS_BASE_ACTIONS | frozenset({"write"})


def anonymous_actions(*, allow_anonymous_create: bool = True) -> frozenset[str]:
    """Return allowed actions for anonymous subjects based on auth configuration."""
    if allow_anonymous_create:
        return ANONYMOUS_ACTIONS
    return ANONYMOUS_BASE_ACTIONS


@dataclass(frozen=True)
class Authority:
    """Result of L3 user-permission evaluation."""

    ok: bool
    scope: Literal["ALL", "SELF", "NONE"]
    user_id: int | None = None


def user_permission(
    credential: Credential | None,
    scope_action: str,
    *,
    allow_anonymous_create: bool = True,
) -> Authority:
    """Evaluate L3 account-level capability and authorization domain for a credential.

    This is the sole security layer that inspects User.is_admin, mapping it strictly
    to the authorization domain ('ALL' vs 'SELF') without overriding L4 policy.
    """
    user = credential.user if credential is not None else None
    if user is None:
        allowed = anonymous_actions(allow_anonymous_create=allow_anonymous_create)
        return Authority(ok=scope_action in allowed, scope="NONE", user_id=None)

    user_id = getattr(user, "id", None)
    if not getattr(user, "is_active", False):
        return Authority(ok=False, scope="NONE", user_id=user_id)

    if scope_action not in USER_ACTIONS and scope_action not in ("forbidden", "comment"):
        return Authority(ok=False, scope="NONE", user_id=user_id)

    scope: Literal["ALL", "SELF"] = "ALL" if getattr(user, "is_admin", False) else "SELF"
    return Authority(ok=True, scope=scope, user_id=user_id)
