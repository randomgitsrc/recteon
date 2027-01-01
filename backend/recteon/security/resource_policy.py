"""L4 Resource-level policy evaluation driven by AUTHZ-SPEC kind and status tiers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from recteon.security.credential import Credential, CredentialKind
from recteon.security.user_permission import Authority


class ResourceKind(str, Enum):
    """Supported L4 resource abstractions."""

    ENTRY = "Entry"
    TEAM = "Team"
    API_KEY = "ApiKey"
    ENTRY_READ_STATS = "EntryReadStats"
    CONTAINER = "Container"


GRANT_CREDENTIAL_KINDS: frozenset[CredentialKind] = frozenset(
    {CredentialKind.SHARE_TOKEN, CredentialKind.SHARE_COOKIE}
)

KIND_TIER: dict[str, dict[str, tuple[str, ...]]] = {
    ResourceKind.ENTRY.value: {
        "read": (
            "is_public",
            "owner",
            "team_member",
            "team_owner",
            "admin_domain",
            "grant",
        ),
        "download": (
            "is_public",
            "owner",
            "team_member",
            "team_owner",
            "admin_domain",
            "grant",
        ),
        "write": ("owner", "admin_domain"),
        "comment": ("owner", "team_member", "team_owner", "admin_domain"),
        "delete": ("owner", "admin_domain"),
        "share": ("owner", "admin_domain"),
    },
    ResourceKind.TEAM.value: {
        "read": ("owner", "team_member"),
        "write": ("owner",),
        "delete": ("owner",),
        "share": (),
    },
    ResourceKind.API_KEY.value: {
        "read": ("owner",),
        "delete": ("owner", "admin_domain"),
    },
    ResourceKind.ENTRY_READ_STATS.value: {
        "read": ("owner", "admin_unconditional"),
    },
    ResourceKind.CONTAINER.value: {
        "write": ("self_owned", "team_member", "team_owner", "public_container"),
    },
}

ENTRY_ARCHIVED_TIER: dict[str, tuple[str, ...]] = {
    "read": ("admin_unconditional", "owner", "live_star"),
    "download": ("admin_unconditional", "owner", "live_star"),
    "write": ("admin_unconditional", "owner"),
    "comment": ("admin_unconditional", "owner"),
    "delete": ("admin_unconditional", "owner"),
    "share": ("admin_unconditional", "owner"),
}


@dataclass(frozen=True)
class Resource:
    """Normalized resource view consumed by L4 policy evaluation."""

    kind: ResourceKind | str
    key: Any = None
    owner_id: int | None = None
    team_id: int | str | None = None
    is_public: bool = False
    status: str = "active"
    is_team_member: bool = False
    is_team_owner: bool = False
    has_live_star: bool = False
    team_member_ids: frozenset[int] | None = None
    team_owner_id: int | None = None
    live_star_user_ids: frozenset[int] | None = None
    created_by_auth_type: str | None = None
    created_by_credential_id: int | None = None

    @classmethod
    def for_entry(
        cls,
        entry: Any,
        *,
        is_team_member: bool = False,
        is_team_owner: bool = False,
        has_live_star: bool = False,
        team_member_ids: frozenset[int] | None = None,
        team_owner_id: int | None = None,
        live_star_user_ids: frozenset[int] | None = None,
    ) -> Resource:
        """Build a Resource view from an Entry model."""
        raw_status = getattr(entry, "status", "active")
        status_val = raw_status.value if isinstance(raw_status, Enum) else str(raw_status)
        return cls(
            kind=ResourceKind.ENTRY,
            key=getattr(entry, "id", None),
            owner_id=getattr(entry, "owner_id", None),
            team_id=getattr(entry, "team_id", None),
            is_public=bool(getattr(entry, "is_public", False)),
            status=status_val,
            is_team_member=is_team_member,
            is_team_owner=is_team_owner,
            has_live_star=has_live_star,
            team_member_ids=team_member_ids,
            team_owner_id=team_owner_id,
            live_star_user_ids=live_star_user_ids,
            created_by_auth_type=getattr(entry, "created_by_auth_type", None),
            created_by_credential_id=getattr(entry, "created_by_credential_id", None),
        )

    @classmethod
    def for_team(
        cls,
        team: Any,
        *,
        is_team_member: bool = False,
        team_member_ids: frozenset[int] | None = None,
    ) -> Resource:
        """Build a Resource view from a Team model."""
        return cls(
            kind=ResourceKind.TEAM,
            key=getattr(team, "id", None),
            owner_id=getattr(team, "owner_id", None),
            team_id=None,
            is_team_member=is_team_member,
            team_member_ids=team_member_ids,
        )

    @classmethod
    def for_api_key(cls, api_key: Any) -> Resource:
        """Build a Resource view from an ApiKey model."""
        return cls(
            kind=ResourceKind.API_KEY,
            key=getattr(api_key, "id", None),
            owner_id=getattr(api_key, "user_id", None),
            team_id=None,
        )

    @classmethod
    def for_read_stats(cls, entry: Any) -> Resource:
        """Build an EntryReadStats Resource view from an Entry model."""
        return cls(
            kind=ResourceKind.ENTRY_READ_STATS,
            key=getattr(entry, "id", None),
            owner_id=getattr(entry, "owner_id", None),
            team_id=getattr(entry, "team_id", None),
        )

    @classmethod
    def for_container(
        cls,
        *,
        owner_id: int | None,
        team_id: int | str | None = None,
        is_public: bool = False,
        is_team_member: bool = False,
        is_team_owner: bool = False,
        team_member_ids: frozenset[int] | None = None,
        team_owner_id: int | None = None,
    ) -> Resource:
        """Build a Container Resource view for creation endpoints."""
        return cls(
            kind=ResourceKind.CONTAINER,
            key=(owner_id, team_id),
            owner_id=owner_id,
            team_id=team_id,
            is_public=is_public,
            is_team_member=is_team_member,
            is_team_owner=is_team_owner,
            team_member_ids=team_member_ids,
            team_owner_id=team_owner_id,
        )


def _eval_predicate(
    predicate: str,
    resource: Resource,
    authority: Authority,
    credential: Credential | None,
) -> bool:
    if predicate == "is_public":
        return resource.is_public is True

    if predicate == "owner":
        return authority.user_id is not None and authority.user_id == resource.owner_id

    if predicate == "team_member":
        kind_str = resource.kind.value if isinstance(resource.kind, Enum) else str(resource.kind)
        target_team_id = resource.key if kind_str == ResourceKind.TEAM.value else resource.team_id
        if target_team_id is None or authority.user_id is None:
            return False
        if resource.is_team_member:
            return True
        return resource.team_member_ids is not None and authority.user_id in resource.team_member_ids

    if predicate == "team_owner":
        if resource.team_id is None or authority.user_id is None:
            return False
        if resource.is_team_owner:
            return True
        return resource.team_owner_id is not None and authority.user_id == resource.team_owner_id

    if predicate == "admin_domain":
        return authority.scope == "ALL" and resource.team_id is None

    if predicate == "grant":
        return (
            credential is not None
            and credential.kind in GRANT_CREDENTIAL_KINDS
            and resource.key is not None
            and resource.key in credential.resource_keys
        )

    if predicate == "live_star":
        if authority.user_id is None:
            return False
        if resource.has_live_star:
            return True
        return (
            resource.live_star_user_ids is not None
            and authority.user_id in resource.live_star_user_ids
        )

    if predicate == "self_owned":
        return (
            authority.user_id is not None
            and resource.owner_id == authority.user_id
            and resource.team_id is None
        )

    if predicate == "admin_unconditional":
        return authority.scope == "ALL"

    if predicate == "public_container":
        return (
            authority.user_id is None
            and resource.is_public is True
            and resource.team_id is None
        )

    return False


def resource_policy(
    resource: Resource | None,
    authority: Authority,
    action: str,
    credential: Credential | None = None,
) -> bool:
    """Evaluate L4 resource policy from authority domain and action tier."""
    if resource is None:
        return True

    kind_str = resource.kind.value if isinstance(resource.kind, Enum) else str(resource.kind)
    status_str = resource.status.value if isinstance(resource.status, Enum) else str(resource.status)

    if kind_str == ResourceKind.ENTRY.value and status_str == "archived":
        if authority.user_id is None:
            return False
        predicates = ENTRY_ARCHIVED_TIER.get(action, ())
    else:
        tier_map = KIND_TIER.get(kind_str)
        if tier_map is None:
            return False
        predicates = tier_map.get(action, ())

    return any(_eval_predicate(pred, resource, authority, credential) for pred in predicates)
