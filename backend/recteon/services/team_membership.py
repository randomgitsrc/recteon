"""Team membership and multi-team share lookup helpers (thin module, shared by read/write services).

Kept dependency-free from other services so entry_service, star_service,
team_service, admin_service, and API routes can import it without import cycles.
"""

from __future__ import annotations

from collections import defaultdict

from sqlmodel import select

from recteon.models import Entry, EntryTeamShare, Team, TeamMember, TeamRef

__all__ = [
    "entry_has_team_member",
    "entry_has_team_owner",
    "entry_team_ids",
    "sync_entry_primary_team_id",
    "team_membership_exists",
    "team_owner_exists",
    "user_accessible_team_ids",
    "visible_entry_team_refs",
    "visible_entry_team_refs_batch",
]


def team_membership_exists(
    session, user_id: int | None, team_id: int | None
) -> bool:
    """Return True if user_id is a member of the team (team_id non-null)."""
    if user_id is None or team_id is None:
        return False
    return (
        session.exec(
            select(TeamMember).where(
                TeamMember.team_id == team_id,
                TeamMember.user_id == user_id,
            )
        ).first()
        is not None
    )


def team_owner_exists(
    session, user_id: int | None, team_id: int | None
) -> bool:
    """Return True if user_id is the owner of the team (team_id non-null)."""
    if user_id is None or team_id is None:
        return False
    return (
        session.exec(
            select(Team).where(
                Team.id == team_id,
                Team.owner_id == user_id,
            )
        ).first()
        is not None
    )


def entry_team_ids(
    session, entry_id: int | None, fallback_team_id: int | None = None
) -> list[int]:
    """Return ordered team IDs linked to entry_id via entry_team_shares.

    Falls back to [fallback_team_id] only when no share rows exist (e.g. raw
    test fixtures that populated Entry.team_id directly without the join table).
    """
    if entry_id is None:
        return [fallback_team_id] if fallback_team_id is not None else []
    rows = session.exec(
        select(EntryTeamShare.team_id)
        .where(EntryTeamShare.entry_id == entry_id)
        .order_by(EntryTeamShare.created_at, EntryTeamShare.team_id)
    ).all()
    if rows:
        return list(rows)
    return [fallback_team_id] if fallback_team_id is not None else []


def entry_has_team_member(
    session,
    user_id: int | None,
    entry_id: int | None,
    fallback_team_id: int | None = None,
) -> bool:
    """Return True if user_id is a member of ANY team linked to the entry."""
    if user_id is None:
        return False
    tids = entry_team_ids(session, entry_id, fallback_team_id)
    if not tids:
        return False
    return (
        session.exec(
            select(TeamMember).where(
                TeamMember.team_id.in_(tids),
                TeamMember.user_id == user_id,
            )
        ).first()
        is not None
    )


def entry_has_team_owner(
    session,
    user_id: int | None,
    entry_id: int | None,
    fallback_team_id: int | None = None,
) -> bool:
    """Return True if user_id owns ANY team linked to the entry."""
    if user_id is None:
        return False
    tids = entry_team_ids(session, entry_id, fallback_team_id)
    if not tids:
        return False
    return (
        session.exec(
            select(Team).where(
                Team.id.in_(tids),
                Team.owner_id == user_id,
            )
        ).first()
        is not None
    )


def user_accessible_team_ids(session, user_id: int | None) -> set[int]:
    """Return all team IDs that user_id owns or belongs to."""
    if user_id is None:
        return set()
    member_ids = set(
        session.exec(
            select(TeamMember.team_id).where(TeamMember.user_id == user_id)
        ).all()
    )
    owned_ids = set(
        session.exec(select(Team.id).where(Team.owner_id == user_id)).all()
    )
    return {tid for tid in (member_ids | owned_ids) if tid is not None}


def visible_entry_team_refs(
    session,
    entry: Entry,
    viewer_user_id: int | None,
    *,
    is_global_api_key: bool = False,
) -> list[TeamRef]:
    """Return caller-scoped TeamRef list for an entry (anti-enumeration).

    - Entry owner and global API key see all teams linked to the entry.
    - Anonymous viewers see [].
    - Any other authenticated viewer (including team members, team owners, and
      admins) sees ONLY the subset of teams they belong to or own.
    """
    tids = entry_team_ids(session, entry.id, entry.team_id)
    if not tids:
        return []

    if not is_global_api_key and (
        viewer_user_id is None or entry.owner_id != viewer_user_id
    ):
        if viewer_user_id is None:
            return []
        accessible = user_accessible_team_ids(session, viewer_user_id)
        tids = [tid for tid in tids if tid in accessible]
        if not tids:
            return []

    team_rows = session.exec(select(Team).where(Team.id.in_(tids))).all()
    team_by_id = {t.id: TeamRef(slug=t.slug, name=t.name) for t in team_rows if t.id is not None}
    return [team_by_id[tid] for tid in tids if tid in team_by_id]


def visible_entry_team_refs_batch(
    session,
    entries: list[Entry],
    viewer_user_id: int | None,
    *,
    is_global_api_key: bool = False,
) -> dict[int, tuple[int | None, list[TeamRef]]]:
    """Batch-resolve caller-scoped (primary_team_id, teams) per entry.id."""
    if not entries:
        return {}
    entry_ids = [e.id for e in entries if e.id is not None]
    shares_by_entry: dict[int, list[int]] = defaultdict(list)
    if entry_ids:
        share_rows = session.exec(
            select(EntryTeamShare.entry_id, EntryTeamShare.team_id)
            .where(EntryTeamShare.entry_id.in_(entry_ids))
            .order_by(EntryTeamShare.created_at, EntryTeamShare.team_id)
        ).all()
        for eid, tid in share_rows:
            shares_by_entry[eid].append(tid)

    # Fallback for raw fixtures that set Entry.team_id without entry_team_shares
    all_tids: set[int] = set()
    for e in entries:
        if e.id is None:
            continue
        tids = shares_by_entry.get(e.id)
        if not tids and e.team_id is not None:
            shares_by_entry[e.id] = [e.team_id]
        all_tids.update(shares_by_entry.get(e.id, []))

    team_by_id: dict[int, TeamRef] = {}
    if all_tids:
        team_rows = session.exec(select(Team).where(Team.id.in_(all_tids))).all()
        team_by_id = {t.id: TeamRef(slug=t.slug, name=t.name) for t in team_rows if t.id is not None}

    accessible: set[int] | None = None
    if not is_global_api_key and viewer_user_id is not None:
        accessible = user_accessible_team_ids(session, viewer_user_id)

    result: dict[int, tuple[int | None, list[TeamRef]]] = {}
    for e in entries:
        if e.id is None:
            continue
        tids = shares_by_entry.get(e.id, [])
        if not tids:
            result[e.id] = (None, [])
            continue
        if is_global_api_key or (viewer_user_id is not None and e.owner_id == viewer_user_id):
            visible_tids = tids
        elif accessible is not None:
            visible_tids = [tid for tid in tids if tid in accessible]
        else:
            visible_tids = []
        refs = [team_by_id[tid] for tid in visible_tids if tid in team_by_id]
        primary_tid = visible_tids[0] if visible_tids else None
        result[e.id] = (primary_tid, refs)
    return result


def sync_entry_primary_team_id(session, entry_id: int) -> int | None:
    """Sync Entry.team_id to the first remaining team in entry_team_shares (or None)."""
    entry = session.get(Entry, entry_id)
    if entry is None:
        return None
    first_tid = session.exec(
        select(EntryTeamShare.team_id)
        .where(EntryTeamShare.entry_id == entry_id)
        .order_by(EntryTeamShare.created_at, EntryTeamShare.team_id)
    ).first()
    entry.team_id = first_tid
    session.add(entry)
    return first_tid
