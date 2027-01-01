"""Entry retrieval, listing, search, response building, and file lookup methods."""

# contract: G11-C5

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import exists, func, or_, text
from sqlmodel import Session, select

from recteon.exceptions import (
    NotFoundError,
)
from recteon.models import (
    Entry,
    EntryListItem,
    EntryListResponse,
    EntryResponse,
    EntryStar,
    EntryStatus,
    EntryTeamShare,
    File,
    FileResponse,
    Team,
    TeamRef,
    User,
)
from recteon.security.access_decision import decide, raise_for_decision
from recteon.security.credential import Credential
from recteon.security.resource_policy import Resource, ResourceKind
from recteon.services.star_service import build_countdown, count_live_stars, find_live_star
from recteon.services.team_membership import (
    entry_has_team_member,
    entry_has_team_owner,
    team_membership_exists,
    visible_entry_team_refs,
    visible_entry_team_refs_batch,
)

from .helpers import (
    _UNSET,
    _fallback_credential,
    _files_of_entry_query,
    team_visible_expr,
)
from .search import (
    build_origin_filter_clauses,
    query_origin_filter_options,
    search_matching_entry_scores,
)


class EntryQueryMixin:
    """Mixin implementing entry read/list/search queries and response builders."""

    def get_entry(
        self,
        slug: str,
        current_user_id: int | None = None,
        is_admin: bool = False,
        include_read_stats: bool = False,
        credential: Credential | None = None,
        is_api_key_auth: bool = False,
        action: str = "read",
        tier: str | None = None,
        version: int | None = None,
    ) -> EntryResponse:
        """Get entry details by slug.

        Private entries are only visible to authorized principals via decide().
        Returns 404 for L4 denials (anti-enumeration), 401/403 for L3/L2 denials.
        """
        from recteon.services.revision_resolver import resolve_entry_version

        effective_user_id = credential.user_id if credential is not None else current_user_id

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")

            cred = (
                credential
                if credential is not None
                else _fallback_credential(session, effective_user_id, is_admin=is_admin)
            )
            if not is_api_key_auth:
                is_team_member = (
                    entry_has_team_member(session, effective_user_id, entry.id, entry.team_id)
                    if effective_user_id is not None
                    else False
                )
                is_team_owner = (
                    entry_has_team_owner(session, effective_user_id, entry.id, entry.team_id)
                    if effective_user_id is not None
                    else False
                )
                has_live_star = (
                    find_live_star(session, entry.id, effective_user_id) is not None
                    if entry.status == EntryStatus.ARCHIVED and effective_user_id is not None
                    else False
                )
                resource = Resource.for_entry(
                    entry,
                    is_team_member=is_team_member,
                    is_team_owner=is_team_owner,
                    has_live_star=has_live_star,
                )
                decision = decide(cred, action, resource, tier=tier)
                raise_for_decision(decision, ResourceKind.ENTRY, message=f"Entry not found: {slug}")

            # Resolve username for owner & caller-scoped teams (anti-enumeration)
            username = self._resolve_username(session, entry.owner_id)
            visible_teams = visible_entry_team_refs(
                session, entry, effective_user_id, is_global_api_key=is_api_key_auth
            )
            primary_team_ref = visible_teams[0] if visible_teams else None
            visible_team_id = entry.team_id if visible_teams else None
            if visible_teams and entry.team_id is not None:
                # Ensure legacy team_id matches a team the caller is allowed to see
                visible_slugs = {t.slug for t in visible_teams}
                primary_row = session.get(Team, entry.team_id)
                if primary_row is None or primary_row.slug not in visible_slugs:
                    first_visible = session.exec(
                        select(Team).where(Team.slug == visible_teams[0].slug)
                    ).first()
                    visible_team_id = first_visible.id if first_visible else None

            snap = resolve_entry_version(
                session,
                entry,
                requested_version=version,
                principal=cred,
                is_global_api_key=is_api_key_auth,
                visible_teams_override=visible_teams,
            )

            is_starred = (
                find_live_star(session, entry.id, effective_user_id) is not None
                if effective_user_id is not None
                else False
            )
            return self._build_response(
                entry,
                snap.to_file_responses(),
                username,
                include_read_stats=include_read_stats,
                star_count=count_live_stars(session, entry.id),
                is_starred=is_starred,
                team=primary_team_ref,
                teams=visible_teams,
                team_id_override=visible_team_id,
                resolved_snapshot=snap,
            )

    def list_entries(
        self,
        q: str | None = None,
        tags: list[str] | None = None,
        status: str | None = None,
        page: int = 1,
        per_page: int = 20,
        current_user_id: int | None = None,
        is_admin: bool = False,
        owner: str | None = None,
        starred: bool = False,
        team: str | None = None,
        credential: Credential | None = None,
        is_api_key_auth: bool = False,
        created_by_agent: str | None = None,
        client_type: str | None = None,
        auth_type: str | None = None,
        created_by_credential_id: int | None = None,
        sort: str | None = None,
    ) -> EntryListResponse:
        """List entries with search, filter, pagination, and visibility.

        Anonymous users see only public entries.
        Logged-in users see public entries + their own private entries + team
        entries of teams they belong to.
        Admin users see all non-team entries + own/member team entries (and all
        archived entries when status="archived").
        owner="me" filters to only entries owned by current_user_id.
        owner=<username> filters to entries owned by that user (case-insensitive).
        team="me" aggregates the current user's team-visible entries only.
        team=<slug> filters to that team (zero-signal for unknown/non-member).
        starred=True lists the current user's starred entries (active + archived,
        visibility is_public OR own OR archived OR team member — consistent with
        the read path).
        """
        effective_user_id = credential.user_id if credential is not None else current_user_id
        effective_is_admin = (
            bool(getattr(credential.user, "is_admin", False))
            if credential is not None and credential.user is not None
            else is_admin
        )

        per_page = min(per_page, self.config.limits.max_per_page)
        page = max(page, 1)
        offset = (page - 1) * per_page

        with Session(self.engine) as session:
            if not is_api_key_auth:
                cred = (
                    credential
                    if credential is not None
                    else _fallback_credential(
                        session, effective_user_id, is_admin=effective_is_admin
                    )
                )
                decision = decide(cred, "read", None)
                raise_for_decision(decision)

            # Build query
            query = select(Entry)
            count_query = select(func.count()).select_from(Entry)

            # Status filter (default: show active, hide archived; owner sees own archived)
            # INFO-4: starred=True 与 status 互斥——starred 时忽略 status（与 owner 同处理）
            if status and not starred:
                query = query.where(Entry.status == status)
                count_query = count_query.where(Entry.status == status)
                if status == EntryStatus.ARCHIVED.value:
                    if effective_is_admin:
                        pass
                    elif effective_user_id:
                        query = query.where(Entry.owner_id == effective_user_id)
                        count_query = count_query.where(Entry.owner_id == effective_user_id)
                    else:
                        return EntryListResponse(
                            items=[],
                            total=0,
                            page=page,
                            per_page=per_page,
                        )
            elif not starred:
                query = query.where(Entry.status != EntryStatus.ARCHIVED)
                count_query = count_query.where(Entry.status != EntryStatus.ARCHIVED)

            # === Phase 1: Resolve owner to user_id ===
            # owner_found tri-state: None (N/A or "me") | True (user exists) | False (user not found)
            owner_found = None
            owner_user_id = None

            # Starred filter is mutually exclusive with owner/status (frontend
            # Starred tab semantics) — skip owner resolution entirely.
            if owner is not None and not starred:
                if owner == "me":
                    if effective_user_id is None:
                        return EntryListResponse(
                            items=[],
                            total=0,
                            page=page,
                            per_page=per_page,
                            owner_found=None,
                        )
                    owner_user_id = effective_user_id
                    # owner_found stays None for "me" (not applicable)
                else:
                    # Real username: case-insensitive lookup
                    user = session.exec(
                        select(User).where(func.lower(User.username) == owner.lower())
                    ).first()
                    if user:
                        owner_user_id = user.id
                        owner_found = True
                    else:
                        return EntryListResponse(
                            items=[],
                            total=0,
                            page=page,
                            per_page=per_page,
                            owner_found=False,
                        )

            # === Phase 2: Apply owner filter to query ===
            if owner_user_id is not None:
                query = query.where(Entry.owner_id == owner_user_id)
                count_query = count_query.where(Entry.owner_id == owner_user_id)

            # === Phase 2.5: Team filter ===
            # team="me" = entries of teams the current user belongs to (aggregate,
            # no is_public/own terms — strictly team scope). team={slug} = explicit
            # filter; unknown/non-member/anon → 200 + empty items (zero signal).
            team_user_id = effective_user_id
            if team is not None:
                if effective_user_id is None:
                    return EntryListResponse(
                        items=[],
                        total=0,
                        page=page,
                        per_page=per_page,
                        owner_found=owner_found,
                    )
                if team == "me":
                    team_cond = team_visible_expr(effective_user_id)
                    query = query.where(team_cond)
                    count_query = count_query.where(team_cond)
                else:
                    team_row = session.exec(
                        select(Team).where(Team.slug == team)
                    ).first()
                    if team_row is None or not (
                        team_row.owner_id == effective_user_id
                        or team_membership_exists(session, effective_user_id, team_row.id)
                    ):
                        return EntryListResponse(
                            items=[],
                            total=0,
                            page=page,
                            per_page=per_page,
                            owner_found=owner_found,
                        )
                    team_match_expr = or_(
                        exists(
                            select(1)
                            .select_from(EntryTeamShare)
                            .where(
                                EntryTeamShare.entry_id == Entry.id,
                                EntryTeamShare.team_id == team_row.id,
                            )
                        ),
                        Entry.team_id == team_row.id,
                    )
                    query = query.where(team_match_expr)
                    count_query = count_query.where(team_match_expr)

            # === Phase 3: Apply visibility filter ===
            if starred:
                # Starred list requires login; visibility = public OR own OR
                # archived OR team-member (decision A read criterion extended by
                # team visibility, BDD-14), scoped to the user's live stars.
                if effective_user_id is None:
                    return EntryListResponse(
                        items=[],
                        total=0,
                        page=page,
                        per_page=per_page,
                        owner_found=owner_found,
                    )
                starred_cond = (
                    Entry.is_public.is_(True)
                    | (Entry.owner_id == effective_user_id)
                    | (Entry.status == EntryStatus.ARCHIVED)
                    | team_visible_expr(effective_user_id)
                )
                query = query.where(starred_cond)
                count_query = count_query.where(starred_cond)
                live_star = exists(
                    select(1)
                    .select_from(EntryStar)
                    .where(
                        EntryStar.entry_id == Entry.id,
                        EntryStar.user_id == effective_user_id,
                        EntryStar.tombstone_id.is_(None),
                    )
                )
                query = query.where(live_star)
                count_query = count_query.where(live_star)
            elif effective_is_admin:
                if status != EntryStatus.ARCHIVED.value:
                    admin_cond = (
                        Entry.team_id.is_(None) | team_visible_expr(effective_user_id)
                        if effective_user_id is not None
                        else Entry.team_id.is_(None)
                    )
                    query = query.where(admin_cond)
                    count_query = count_query.where(admin_cond)
            elif team_user_id is not None and team is not None:
                # team filter already applied above; visibility in team scope
                # is inherently restricted to member-visible entries (the filter
                # itself enforces it) — no extra is_public term needed.
                pass
            elif effective_user_id is None:
                query = query.where(Entry.is_public.is_(True))
                count_query = count_query.where(Entry.is_public.is_(True))
            else:
                team_or_own = Entry.is_public.is_(True) | (
                    Entry.owner_id == effective_user_id
                ) | team_visible_expr(effective_user_id)
                query = query.where(team_or_own)
                count_query = count_query.where(team_or_own)

            # Tags filter — use json_each for exact match (fixes non-ASCII tag filtering)
            if tags:
                for tag in tags:
                    tag_filter = text(
                        "EXISTS (SELECT 1 FROM json_each(entries.tags) WHERE json_each.value = :tag)"
                    ).bindparams(tag=tag)
                    query = query.where(tag_filter)
                    count_query = count_query.where(tag_filter)

            if any([created_by_agent, client_type, auth_type, created_by_credential_id is not None]):
                if not (is_api_key_auth or effective_is_admin or effective_user_id is not None):
                    return EntryListResponse(items=[], total=0, page=page, per_page=per_page, owner_found=owner_found)
                for clause in build_origin_filter_clauses(
                    effective_user_id=effective_user_id, effective_is_admin=effective_is_admin,
                    is_api_key_auth=is_api_key_auth, created_by_agent=created_by_agent,
                    client_type=client_type, auth_type=auth_type,
                    created_by_credential_id=created_by_credential_id,
                ):
                    query = query.where(clause)
                    count_query = count_query.where(clause)

            # Safe hybrid search (FTS5 + literal verification; never swallows errors)
            normalized_q = q.strip() if q else ""
            effective_sort = sort or ("relevance" if normalized_q else "newest")
            search_scores: dict[int, float] | None = None

            if normalized_q:
                search_scores = search_matching_entry_scores(
                    session, getattr(self, "storage", None), normalized_q
                )
                if not search_scores:
                    return EntryListResponse(
                        items=[], total=0, page=page, per_page=per_page, owner_found=owner_found
                    )
                matched_ids = list(search_scores.keys())
                query = query.where(Entry.id.in_(matched_ids))
                count_query = count_query.where(Entry.id.in_(matched_ids))

            total = session.exec(count_query).one()

            if normalized_q and effective_sort == "relevance" and search_scores is not None:
                scoped = session.exec(query).all()
                scoped.sort(
                    key=lambda e: (search_scores.get(e.id or 0, 0.0), e.created_at.timestamp() if e.created_at else 0.0, e.id or 0),
                    reverse=True,
                )
                entries = scoped[offset : offset + per_page]
            elif effective_sort == "oldest":
                entries = session.exec(query.order_by(Entry.created_at.asc(), Entry.id.asc()).offset(offset).limit(per_page)).all()
            else:
                entries = session.exec(query.order_by(Entry.created_at.desc(), Entry.id.desc()).offset(offset).limit(per_page)).all()

            # Batch resolve usernames (solve N+1 problem)
            owner_ids = [e.owner_id for e in entries if e.owner_id is not None]
            username_map = {}
            if owner_ids:
                users = session.exec(select(User).where(User.id.in_(set(owner_ids)))).all()
                username_map = {u.id: u.username for u in users}

            # INFO-2/F8: batch star_count + is_starred for the current page
            # (replaces per-row count_live_stars/find_live_star → 3 queries/row)
            entry_ids = [e.id for e in entries]
            star_count_map: dict[int, int] = {}
            starred_ids: set[int] = set()
            if entry_ids:
                star_rows = session.exec(
                    select(EntryStar.entry_id, func.count())
                    .where(
                        EntryStar.entry_id.in_(entry_ids),
                        EntryStar.tombstone_id.is_(None),
                    )
                    .group_by(EntryStar.entry_id)
                ).all()
                star_count_map = dict(star_rows)
                if effective_user_id is not None:
                    starred_rows = session.exec(
                        select(EntryStar.entry_id).where(
                            EntryStar.entry_id.in_(entry_ids),
                            EntryStar.user_id == effective_user_id,
                            EntryStar.tombstone_id.is_(None),
                        )
                    ).all()
                    starred_ids = set(starred_rows)

            # Batch resolve caller-scoped team refs for the current page (anti-enumeration)
            visible_teams_map = visible_entry_team_refs_batch(
                session, list(entries), effective_user_id, is_global_api_key=is_api_key_auth
            )

            items = []
            for e in entries:
                # Get file count
                file_count = session.exec(
                    select(func.count()).select_from(File).where(File.entry_id == e.id)
                ).one()
                username = username_map.get(e.owner_id) if e.owner_id else None
                is_starred = e.id in starred_ids if effective_user_id is not None else False
                vis_tid, vis_teams = visible_teams_map.get(e.id, (None, []))
                items.append(
                    EntryListItem(
                        id=e.id,
                        slug=e.slug,
                        summary=e.summary,
                        tags=e.tags,
                        status=e.status,
                        file_count=file_count,
                        is_public=e.is_public,
                        owner_id=e.owner_id,
                        username=username,
                        team_id=vis_tid,
                        team=vis_teams[0] if vis_teams else None,
                        teams=vis_teams,
                        expires_at=e.expires_at,
                        archived_at=e.archived_at,
                        created_at=e.created_at,
                        updated_at=e.updated_at,
                        star_count=star_count_map.get(e.id, 0),
                        is_starred=is_starred,
                        countdown=build_countdown(e, is_starred=is_starred),
                    )
                )

        return EntryListResponse(
            items=items,
            total=total,
            page=page,
            per_page=per_page,
            owner_found=owner_found,
        )


    def _build_response(
        self,
        entry: Entry,
        files: list[File] | list[FileResponse],
        username: str | None = None,
        include_read_stats: bool = False,
        star_count: int = 0,
        is_starred: bool = False,
        team: TeamRef | None = None,
        teams: list[TeamRef] | None = None,
        team_id_override: int | None = _UNSET,
        resolved_snapshot: Any | None = None,
    ) -> EntryResponse:
        """Build EntryResponse from Entry + File records or resolved snapshot."""
        from recteon.services.revision_resolver import build_pinned_url

        file_responses = []
        for f in files:
            if isinstance(f, FileResponse):
                file_responses.append(f)
            else:
                file_responses.append(
                    FileResponse(
                        id=f.id,
                        path=f.path,
                        filename=f.filename,
                        language=f.language,
                        is_binary=f.is_binary,
                        is_primary=f.is_primary,
                        size=f.size,
                        line_count=f.line_count,
                        sha256=f.sha256,
                    )
                )

        read_stats = None
        if include_read_stats:
            tracking_service = self._read_tracking_service
            if tracking_service is None:
                from recteon.services.read_tracking_service import ReadTrackingService

                tracking_service = ReadTrackingService(self.engine)
            read_stats = tracking_service.get_read_stats(entry.id)

        head_v = int(getattr(entry, "head_version", 0) or 0)
        entry_uid = getattr(entry, "entry_uid", None)
        aud_gen = int(getattr(entry, "audience_generation", 1) or 1)
        team_hist_start = int(getattr(entry, "team_history_start_version", 1) or 1)
        resolved_v = resolved_snapshot.resolved_version if resolved_snapshot is not None else head_v
        is_hist = (
            bool(resolved_snapshot.is_historical)
            if resolved_snapshot is not None
            else False
        )
        pinned_url = (
            resolved_snapshot.pinned_url
            if resolved_snapshot is not None
            else build_pinned_url(entry_uid, resolved_v)
        )

        return EntryResponse(
            id=entry.id,
            slug=entry.slug,
            summary=entry.summary,
            status=entry.status,
            tags=entry.tags,
            files=file_responses,
            is_public=entry.is_public,
            owner_id=entry.owner_id,
            username=username,
            team_id=entry.team_id if team_id_override is _UNSET else team_id_override,
            team=team,
            teams=list(teams) if teams is not None else ([team] if team is not None else []),
            expires_at=entry.expires_at,
            archived_at=entry.archived_at,
            created_at=entry.created_at,
            updated_at=entry.updated_at,
            read_stats=read_stats,
            star_count=star_count,
            is_starred=is_starred,
            countdown=build_countdown(entry, is_starred=is_starred),
            entry_uid=entry_uid,
            head_version=head_v,
            resolved_version=resolved_v,
            is_historical=is_hist,
            audience_generation=aud_gen,
            team_history_start_version=team_hist_start,
            pinned_url=pinned_url,
        )

    def _get_share_service(self):
        if self._share_service is not None:
            return self._share_service
        from recteon.services.share_service import ShareService

        return ShareService(self.engine, self.config)

    def get_entry_with_share(
        self,
        slug: str,
        share_token: str,
        share_service,
        *,
        version: int | None = None,
    ) -> tuple[EntryResponse, Any] | None:
        """Get entry with share token validation.

        Returns (EntryResponse, EntryShare) on success, None on failure.
        For share access, share_context is set in the response.
        """
        from recteon.services.revision_resolver import resolve_entry_version

        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                return None

            if entry.is_public:
                return None

            now = datetime.now(timezone.utc)
            if entry.expires_at:
                entry_exp = (
                    entry.expires_at.replace(tzinfo=timezone.utc)
                    if entry.expires_at.tzinfo is None
                    else entry.expires_at
                )
                if entry_exp <= now:
                    return None

            entry_share = share_service.verify_share_token(entry.id, share_token)
            if not entry_share:
                return None

            username = self._resolve_username(session, entry.owner_id)
            shared_by = self._resolve_username(session, entry_share.created_by)

            snap = resolve_entry_version(
                session,
                entry,
                requested_version=version,
                share=entry_share,
                shared_by=shared_by,
            )

            response = self._build_response(
                entry,
                snap.to_file_responses(),
                username,
                resolved_snapshot=snap,
            )
            from recteon.models import EntryShareContext

            # Share access never discloses team membership (shared contract).
            response.team_id = None
            response.team = None
            response.teams = []
            response.share_context = EntryShareContext(
                is_share_access=True,
                shared_by=shared_by,
            )
            return response, entry_share

    def get_file_record(self, entry_id: int, file_id: int) -> File | None:
        """Query a file record by entry_id and file_id."""
        with Session(self.engine) as session:
            return session.exec(
                select(File).where(File.id == file_id, File.entry_id == entry_id)
            ).first()

    def read_file_content(self, entry_id: int, filename: str, path: str | None) -> bytes:
        """Read file content from disk via storage."""
        return self.storage.read_file(entry_id, filename, path)

    def get_entry_record(self, entry_id: int) -> Entry | None:
        """Query an entry record by ID."""
        with Session(self.engine) as session:
            return session.exec(select(Entry).where(Entry.id == entry_id)).first()

    def get_entry_by_slug(self, slug: str) -> Entry | None:
        """Query an entry record by slug."""
        with Session(self.engine) as session:
            return session.exec(select(Entry).where(Entry.slug == slug)).first()

    def get_entry_by_api_key(self, slug: str) -> Entry:
        """Fetch an entry row for the global master key (reads everything).

        The global key bypasses visibility checks (same semantics as raw/file
        global-key branches). Raises NotFoundError when the slug is unknown.
        """
        with Session(self.engine) as session:
            entry = session.exec(select(Entry).where(Entry.slug == slug)).first()
            if not entry:
                raise NotFoundError(f"Entry not found: {slug}")
            # Refresh file relationship for the caller (download iterates files).
            entry.files = session.exec(_files_of_entry_query(entry.id)).all()
            return entry

    def get_entry_files(self, entry_id: int) -> list[File]:
        """Query all files for an entry, in the contract order (BDD-13)."""
        with Session(self.engine) as session:
            return list(session.exec(_files_of_entry_query(entry_id)).all())

    def get_files_by_ids(self, entry_id: int, file_ids: list[int]) -> list[File]:
        """Query files by IDs within an entry."""
        with Session(self.engine) as session:
            return list(
                session.exec(
                    select(File).where(
                        File.id.in_(file_ids),
                        File.entry_id == entry_id,
                    )
                ).all()
            )

    def get_origin_filter_options(self, **kwargs: Any) -> dict[str, Any]:
        """Return dynamic origin filter options strictly within caller's authorized scope."""
        cred = kwargs.get("credential")
        uid = cred.user_id if cred is not None else kwargs.get("current_user_id")
        is_adm = (
            bool(getattr(cred.user, "is_admin", False))
            if cred is not None and cred.user is not None
            else bool(kwargs.get("is_admin", False))
        )
        api_key_auth = bool(kwargs.get("is_api_key_auth", False))
        with Session(self.engine) as session:
            if not api_key_auth:
                eff = cred if cred is not None else _fallback_credential(session, uid, is_admin=is_adm)
                raise_for_decision(decide(eff, "read", None))
            return query_origin_filter_options(
                session, effective_user_id=uid, effective_is_admin=is_adm,
                is_api_key_auth=api_key_auth, status=kwargs.get("status"),
                owner=kwargs.get("owner"), team=kwargs.get("team"),
                starred=bool(kwargs.get("starred", False)), tags=kwargs.get("tags"),
            )
