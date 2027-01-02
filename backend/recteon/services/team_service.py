"""Team business logic — CRUD + member management (TPV0095).

Owner-only write operations raise NotFoundError for non-owners/members to keep
enumeration semantics uniform (same 404 as "team does not exist").
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from recteon.exceptions import NotFoundError, ValidationError
from recteon.models import (
    Team,
    TeamDetail,
    TeamMember,
    TeamMemberInfo,
    TeamsListResponse,
    TeamSummary,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import SESSION_FULL_SCOPES, Credential, CredentialKind
from recteon.security.resource_policy import Resource, ResourceKind

TEAM_NAME_MAX = 64
SLUG_PATTERN = re.compile(r"^[a-z0-9_-]+$")


def _slugify(name: str) -> str:
    """Best-effort slug from a team name (lowercase, hyphens for spaces)."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "team"


def _fallback_credential(
    session: Session | None,
    user_id: int | None,
    *,
    is_admin: bool = False,
) -> Credential | None:
    if user_id is None:
        return None
    user = session.get(User, user_id) if session is not None else None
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


def _bump_audience_on_team_detach(session: Session, entry_ids: set[int] | list[int]) -> None:
    """Atomically advance audience_generation and team_history_start_version for detached entries."""
    from recteon.models import Entry

    for eid in entry_ids:
        if eid is None:
            continue
        entry = session.get(Entry, eid)
        if entry is None:
            continue
        entry.audience_generation = int(entry.audience_generation or 1) + 1
        if int(entry.head_version or 0) > 0:
            entry.team_history_start_version = int(entry.head_version)
        session.add(entry)


class TeamService:
    """Business logic for team CRUD and membership."""

    def __init__(self, engine: Any):
        self.engine = engine

    def _resolve_team(self, session: Session, slug: str) -> Team:
        team = session.exec(select(Team).where(Team.slug == slug)).first()
        if not team:
            raise NotFoundError(f"Team not found: {slug}")
        return team

    def create_team(
        self,
        name: str,
        owner_id: int,
        credential: Credential | None = None,
    ) -> TeamDetail:
        name = (name or "").strip()
        if not name:
            raise ValidationError("Team name is required")
        if len(name) > TEAM_NAME_MAX:
            raise ValidationError(f"Team name exceeds max length ({TEAM_NAME_MAX})")
        with Session(self.engine) as session:
            cred = credential or _fallback_credential(session, owner_id)
            decision = decide(
                cred,
                "write",
                Resource.for_container(owner_id=owner_id, team_id=None),
            )
            raise_for_decision(decision, ResourceKind.CONTAINER)
            slug = _slugify(name)
            base_slug = slug
            n = 1
            while True:
                try:
                    from recteon.database import allocate_monotonic_id
                    team = Team(
                        id=allocate_monotonic_id(session, "teams"),
                        name=name,
                        slug=slug,
                        owner_id=owner_id,
                    )
                    session.add(team)
                    session.commit()
                    session.refresh(team)
                    break
                except IntegrityError:
                    session.rollback()
                    # owner-scope duplicate name vs global slug collision are
                    # indistinguishable here — probe which one happened.
                    duplicate_name = session.exec(
                        select(Team).where(Team.owner_id == owner_id, Team.name == name)
                    ).first()
                    if duplicate_name:
                        raise ValidationError(
                            f"You already have a team named '{name}'"
                        ) from None
                    slug = f"{base_slug}-{n}"
                    n += 1
            return self._build_detail(session, team)

    def get_team(
        self,
        slug: str,
        current_user_id: int,
        is_admin: bool = False,
        credential: Credential | None = None,
    ) -> TeamDetail:
        """Team detail — owner or member only (404 otherwise)."""
        with Session(self.engine) as session:
            team = self._resolve_team(session, slug)
            is_member = self._is_member(session, team.id, current_user_id)
            cred = credential or _fallback_credential(
                session, current_user_id, is_admin=is_admin
            )
            decision = decide(
                cred,
                "read",
                Resource.for_team(team, is_team_member=is_member),
            )
            raise_for_decision(decision, ResourceKind.TEAM, message=f"Team not found: {slug}")
            return self._build_detail(session, team)

    def list_teams(
        self,
        current_user_id: int,
        credential: Credential | None = None,
    ) -> TeamsListResponse:
        """owned + joined partitions for the current user."""
        with Session(self.engine) as session:
            cred = credential or _fallback_credential(session, current_user_id)
            decision = decide(cred, "read", resource=None)
            raise_for_decision(decision, ResourceKind.TEAM)
            owned = session.exec(
                select(Team).where(Team.owner_id == current_user_id).order_by(Team.created_at)
            ).all()
            joined_teams = session.exec(
                select(Team)
                .join(TeamMember, TeamMember.team_id == Team.id)
                .where(
                    TeamMember.user_id == current_user_id,
                    Team.owner_id != current_user_id,
                )
                .order_by(Team.created_at)
            ).all()
            return TeamsListResponse(
                owned=[self._summary(session, t) for t in owned],
                joined=[self._summary(session, t) for t in joined_teams],
            )

    def rename_team(
        self,
        slug: str,
        name: str,
        current_user_id: int,
        credential: Credential | None = None,
    ) -> TeamDetail:
        name = (name or "").strip()
        if not name:
            raise ValidationError("Team name is required")
        if len(name) > TEAM_NAME_MAX:
            raise ValidationError(f"Team name exceeds max length ({TEAM_NAME_MAX})")
        with Session(self.engine) as session:
            team = self._resolve_team(session, slug)
            cred = credential or _fallback_credential(session, current_user_id)
            decision = decide(cred, "write", Resource.for_team(team))
            raise_for_decision(decision, ResourceKind.TEAM, message=f"Team not found: {slug}")
            dup = session.exec(
                select(Team).where(Team.owner_id == current_user_id, Team.name == name)
            ).first()
            if dup and dup.id != team.id:
                raise ValidationError(f"You already have a team named '{name}'")
            team.name = name
            team.updated_at = datetime.now(timezone.utc)
            session.add(team)
            session.commit()
            session.refresh(team)
            return self._build_detail(session, team)

    def delete_team(
        self,
        slug: str,
        current_user_id: int,
        credential: Credential | None = None,
    ) -> None:
        with Session(self.engine) as session:
            team = self._resolve_team(session, slug)
            cred = credential or _fallback_credential(session, current_user_id)
            decision = decide(cred, "delete", Resource.for_team(team))
            raise_for_decision(decision, ResourceKind.TEAM, message=f"Team not found: {slug}")
            from sqlalchemy import update as sa_update

            from recteon.database import _table_exists, bump_monotonic_watermark
            from recteon.models import ApiKey, OAuthGrant

            bump_monotonic_watermark(session, "teams", team.id)
            if team.id is not None:
                session.exec(
                    sa_update(ApiKey)
                    .where(ApiKey.default_team_id == team.id)
                    .values(default_team_id=None, default_visibility="private")
                )
                if _table_exists(session.connection(), "oauth_grants"):
                    session.exec(
                        sa_update(OAuthGrant)
                        .where(OAuthGrant.default_team_id == team.id)
                        .values(default_team_id=None, default_visibility="private")
                    )
            if team.id is not None:
                from sqlalchemy import delete as sa_delete

                from recteon.models import Entry, EntryTeamShare
                from recteon.services.team_membership import sync_entry_primary_team_id

                affected_ids = set(
                    session.exec(
                        select(EntryTeamShare.entry_id).where(EntryTeamShare.team_id == team.id)
                    ).all()
                ) | set(
                    session.exec(select(Entry.id).where(Entry.team_id == team.id)).all()
                )
                session.exec(
                    sa_delete(EntryTeamShare).where(EntryTeamShare.team_id == team.id)
                )
                session.flush()
                for eid in affected_ids:
                    if eid is not None:
                        sync_entry_primary_team_id(session, eid)
                _bump_audience_on_team_detach(session, affected_ids)
            session.delete(team)
            session.commit()

    def add_member(
        self,
        slug: str,
        username: str,
        current_user_id: int,
        credential: Credential | None = None,
    ) -> TeamDetail:
        with Session(self.engine) as session:
            team = self._resolve_team(session, slug)
            cred = credential or _fallback_credential(session, current_user_id)
            decision = decide(cred, "write", Resource.for_team(team))
            raise_for_decision(decision, ResourceKind.TEAM, message=f"Team not found: {slug}")
            user = session.exec(select(User).where(User.username == username)).first()
            if not user:
                raise NotFoundError(f"User not found: {username}")
            if user.id == team.owner_id:
                raise ValidationError("The team owner is already a member")
            existing = session.exec(
                select(TeamMember).where(
                    TeamMember.team_id == team.id, TeamMember.user_id == user.id
                )
            ).first()
            if existing:
                raise ValidationError(f"{username} is already a member")
            session.add(
                TeamMember(team_id=team.id, user_id=user.id, joined_at=datetime.now(timezone.utc))
            )
            session.commit()
            session.refresh(team)
            return self._build_detail(session, team)

    def remove_member(
        self,
        slug: str,
        member_user_id: int,
        current_user_id: int,
        credential: Credential | None = None,
    ) -> TeamDetail:
        with Session(self.engine) as session:
            team = self._resolve_team(session, slug)
            cred = credential or _fallback_credential(session, current_user_id)
            decision = decide(cred, "write", Resource.for_team(team))
            raise_for_decision(decision, ResourceKind.TEAM, message=f"Team not found: {slug}")
            if member_user_id == team.owner_id:
                raise ValidationError("Cannot remove the team owner")
            membership = session.exec(
                select(TeamMember).where(
                    TeamMember.team_id == team.id, TeamMember.user_id == member_user_id
                )
            ).first()
            if not membership:
                raise NotFoundError(f"Member not found: {member_user_id}")
            from sqlalchemy import update as sa_update

            from recteon.models import ApiKey, OAuthGrant

            if team.id is not None:
                session.exec(
                    sa_update(ApiKey)
                    .where(ApiKey.user_id == member_user_id, ApiKey.default_team_id == team.id)
                    .values(default_team_id=None, default_visibility="private")
                )
                from recteon.database import _table_exists

                if _table_exists(session.connection(), "oauth_grants"):
                    session.exec(
                        sa_update(OAuthGrant)
                        .where(
                            OAuthGrant.user_id == member_user_id,
                            OAuthGrant.default_team_id == team.id,
                        )
                        .values(default_team_id=None, default_visibility="private")
                    )
            if team.id is not None:
                from sqlalchemy import delete as sa_delete

                from recteon.models import Entry, EntryTeamShare
                from recteon.services.team_membership import sync_entry_primary_team_id

                member_entry_ids = [
                    eid
                    for eid in session.exec(
                        select(Entry.id).where(Entry.owner_id == member_user_id)
                    ).all()
                    if eid is not None
                ]
                if member_entry_ids:
                    detached_ids = set(
                        session.exec(
                            select(EntryTeamShare.entry_id).where(
                                EntryTeamShare.team_id == team.id,
                                EntryTeamShare.entry_id.in_(member_entry_ids),
                            )
                        ).all()
                    ) | set(
                        session.exec(
                            select(Entry.id).where(
                                Entry.id.in_(member_entry_ids),
                                Entry.team_id == team.id,
                            )
                        ).all()
                    )
                    session.exec(
                        sa_delete(EntryTeamShare).where(
                            EntryTeamShare.team_id == team.id,
                            EntryTeamShare.entry_id.in_(member_entry_ids),
                        )
                    )
                    session.flush()
                    for eid in member_entry_ids:
                        sync_entry_primary_team_id(session, eid)
                    _bump_audience_on_team_detach(session, detached_ids)
            session.delete(membership)
            session.commit()
            session.refresh(team)
            return self._build_detail(session, team)

    def leave_team(
        self,
        slug: str,
        current_user_id: int,
        credential: Credential | None = None,
    ) -> None:
        """Self-exit a team. Owner cannot leave (must delete instead)."""
        with Session(self.engine) as session:
            team = self._resolve_team(session, slug)
            membership = session.exec(
                select(TeamMember).where(
                    TeamMember.team_id == team.id, TeamMember.user_id == current_user_id
                )
            ).first()
            cred = credential or _fallback_credential(session, current_user_id)
            decision = decide(
                cred,
                "write",
                Resource.for_team(team, is_team_member=membership is not None),
                tier="read",
            )
            raise_for_decision(decision, ResourceKind.TEAM, message=f"Team not found: {slug}")
            if team.owner_id == current_user_id:
                raise ValidationError("The team owner cannot leave; delete the team instead")
            if not membership:
                raise NotFoundError(f"Team not found: {slug}")
            from sqlalchemy import update as sa_update

            from recteon.models import ApiKey, OAuthGrant

            if team.id is not None:
                session.exec(
                    sa_update(ApiKey)
                    .where(ApiKey.user_id == current_user_id, ApiKey.default_team_id == team.id)
                    .values(default_team_id=None, default_visibility="private")
                )
                from recteon.database import _table_exists

                if _table_exists(session.connection(), "oauth_grants"):
                    session.exec(
                        sa_update(OAuthGrant)
                        .where(
                            OAuthGrant.user_id == current_user_id,
                            OAuthGrant.default_team_id == team.id,
                        )
                        .values(default_team_id=None, default_visibility="private")
                    )
            if team.id is not None:
                from sqlalchemy import delete as sa_delete

                from recteon.models import Entry, EntryTeamShare
                from recteon.services.team_membership import sync_entry_primary_team_id

                my_entry_ids = [
                    eid
                    for eid in session.exec(
                        select(Entry.id).where(Entry.owner_id == current_user_id)
                    ).all()
                    if eid is not None
                ]
                if my_entry_ids:
                    detached_ids = set(
                        session.exec(
                            select(EntryTeamShare.entry_id).where(
                                EntryTeamShare.team_id == team.id,
                                EntryTeamShare.entry_id.in_(my_entry_ids),
                            )
                        ).all()
                    ) | set(
                        session.exec(
                            select(Entry.id).where(
                                Entry.id.in_(my_entry_ids),
                                Entry.team_id == team.id,
                            )
                        ).all()
                    )
                    session.exec(
                        sa_delete(EntryTeamShare).where(
                            EntryTeamShare.team_id == team.id,
                            EntryTeamShare.entry_id.in_(my_entry_ids),
                        )
                    )
                    session.flush()
                    for eid in my_entry_ids:
                        sync_entry_primary_team_id(session, eid)
                    _bump_audience_on_team_detach(session, detached_ids)
            session.delete(membership)
            session.commit()

    def resolve_team_id(self, slug: str) -> int | None:
        """Resolve a team slug to its id, or None (no existence leak)."""
        with Session(self.engine) as session:
            team = session.exec(select(Team).where(Team.slug == slug)).first()
            return team.id if team else None

    def get_team_row(self, slug: str) -> Team | None:
        with Session(self.engine) as session:
            return session.exec(select(Team).where(Team.slug == slug)).first()

    def _is_member(self, session: Session, team_id: int, user_id: int) -> bool:
        return (
            session.exec(
                select(TeamMember).where(
                    TeamMember.team_id == team_id, TeamMember.user_id == user_id
                )
            ).first()
            is not None
        )

    def _member_count(self, session: Session, team_id: int) -> int:
        return session.exec(
            select(func.count()).select_from(TeamMember).where(TeamMember.team_id == team_id)
        ).one()

    def _summary(self, session: Session, team: Team) -> TeamSummary:
        return TeamSummary(
            slug=team.slug,
            name=team.name,
            member_count=self._member_count(session, team.id),
        )

    def _build_detail(self, session: Session, team: Team) -> TeamDetail:
        owner = session.exec(select(User).where(User.id == team.owner_id)).first()
        members_rows = session.exec(
            select(TeamMember, User)
            .join(User, User.id == TeamMember.user_id)
            .where(TeamMember.team_id == team.id)
            .order_by(TeamMember.joined_at)
        ).all()
        members = [TeamMemberInfo(id=u.id, username=u.username) for _tm, u in members_rows]
        return TeamDetail(
            slug=team.slug,
            name=team.name,
            member_count=len(members),
            owner_username=owner.username if owner else None,
            members=members,
        )
