"""Single L4 access decision gateway uniting L3, L2, and L4 evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal

from recteon.exceptions import (
    AuthenticationError,
    ForbiddenError,
    NotFoundError,
    ParameterValidationError,
)
from recteon.security.credential import Credential
from recteon.security.credential_limit import credential_limit
from recteon.security.resource_policy import Resource, ResourceKind, resource_policy
from recteon.security.user_permission import user_permission


@dataclass(frozen=True)
class Decision:
    """Result of unified L3 -> L2 -> L4 authorization evaluation."""

    allow: bool
    failed_layer: Literal["L3", "L2", "L4"] | None
    reason: str


DENY_STATUS: dict[str, int] = {
    ResourceKind.ENTRY.value: 404,
    ResourceKind.TEAM.value: 404,
    ResourceKind.API_KEY.value: 403,
    ResourceKind.ENTRY_READ_STATS.value: 404,
    ResourceKind.CONTAINER.value: 422,
}

LAYER_STATUS: dict[str, Any] = {
    "L3": 401,
    "L2": 403,
    "L4": DENY_STATUS,
}


def layer_status(
    layer_or_decision: Decision | Literal["L3", "L2", "L4"] | None,
    resource_kind: ResourceKind | str | None = None,
) -> int:
    """Map a failed authorization layer (or Decision) to its canonical HTTP status code."""
    if isinstance(layer_or_decision, Decision):
        if layer_or_decision.allow or layer_or_decision.failed_layer is None:
            return 200
        failed_layer: Literal["L3", "L2", "L4"] | None = layer_or_decision.failed_layer
    else:
        failed_layer = layer_or_decision

    if failed_layer == "L3":
        return 401
    if failed_layer == "L2":
        return 403
    if failed_layer == "L4":
        kind_key = (
            resource_kind.value if isinstance(resource_kind, Enum) else resource_kind
        )
        if kind_key is not None and kind_key in DENY_STATUS:
            return DENY_STATUS[kind_key]
        return 404
    return 200


def raise_for_decision(
    decision: Decision,
    resource_kind: ResourceKind | str | None = None,
    *,
    message: str | None = None,
) -> None:
    """Raise the canonical RecteonError corresponding to a denied Decision."""
    if decision.allow:
        return

    status = layer_status(decision, resource_kind)
    msg = (message or decision.reason) if decision.failed_layer == "L4" else decision.reason
    if status == 401:
        raise AuthenticationError(msg)
    if status == 403:
        raise ForbiddenError(msg)
    if status == 422:
        raise ParameterValidationError(msg)
    raise NotFoundError(msg)


def decide(
    credential: Credential | None,
    action: str,
    resource: Resource | None = None,
    *,
    tier: str | None = None,
    allow_anonymous_create: bool = True,
) -> Decision:
    """Evaluate unified access decision in strict order: L3 -> L2 -> L4.

    Supports both resource-present requests and resource=None list/batch endpoints.
    """
    authority = user_permission(
        credential,
        action,
        allow_anonymous_create=allow_anonymous_create,
    )
    if not authority.ok:
        return Decision(
            allow=False,
            failed_layer="L3",
            reason="User permission denied",
        )

    effective_tier = tier if tier is not None else action
    if (
        resource is not None
        and tier is None
        and action == "forbidden"
        and (
            resource.kind == ResourceKind.API_KEY
            or resource.kind == ResourceKind.API_KEY.value
        )
    ):
        effective_tier = "delete"

    # For concrete ENTRY resources, verify resource access (L4 -> 404) BEFORE
    # credential scope/delete_policy (L2 -> 403) so unauthorized callers cannot
    # distinguish another user's private entry (403) from a nonexistent slug (404).
    is_entry_resource = resource is not None and (
        resource.kind == ResourceKind.ENTRY or resource.kind == ResourceKind.ENTRY.value
    )
    if is_entry_resource and not resource_policy(resource, authority, effective_tier, credential):
        return Decision(
            allow=False,
            failed_layer="L4",
            reason="Resource policy denied",
        )

    if not credential_limit(
        credential,
        action,
        allow_anonymous_create=allow_anonymous_create,
    ):
        return Decision(
            allow=False,
            failed_layer="L2",
            reason="Credential scope insufficient",
        )

    if resource is None:
        return Decision(allow=True, failed_layer=None, reason="ok")

    if action == "delete" and credential is not None and is_entry_resource:
        policy = (getattr(credential, "delete_policy", None) or "any").strip().lower()
        if policy == "disabled":
            return Decision(
                allow=False,
                failed_layer="L2",
                reason="Credential delete policy disables deletion",
            )
        if policy == "own_only":
            cred_id = getattr(credential, "effective_credential_id", None)
            cred_auth = getattr(credential, "effective_auth_type", None)
            if (
                cred_id is None
                or resource.created_by_credential_id is None
                or resource.created_by_credential_id != cred_id
                or resource.created_by_auth_type != cred_auth
            ):
                return Decision(
                    allow=False,
                    failed_layer="L2",
                    reason="Credential may only delete entries it created",
                )

    if not is_entry_resource and not resource_policy(resource, authority, effective_tier, credential):
        return Decision(
            allow=False,
            failed_layer="L4",
            reason="Resource policy denied",
        )

    return Decision(allow=True, failed_layer=None, reason="ok")
