"""Safe hybrid search (FTS5 + literal verification) and DB-level origin filtering."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import String, cast, exists, func, literal, or_, text
from sqlmodel import Session, select

from recteon.models import Entry, EntryStar, EntryStatus, EntryTeamShare, File, Team, User
from recteon.services.team_membership import team_membership_exists
from recteon.text_utils import (
    build_fts5_match_expression,
    escape_like_pattern,
    parse_search_terms,
    term_has_significant_punctuation,
)

from .helpers import team_visible_expr

logger = logging.getLogger(__name__)

UNKNOWN_ORIGIN_SENTINEL = "__unknown__"


def _literal_like_clause(term: str):
    """Build SQLAlchemy OR-expression for case-insensitive substring match across entry metadata & filenames."""
    pat = f"%{escape_like_pattern(term.lower())}%"
    file_exists = exists(
        select(1)
        .select_from(File)
        .where(
            File.entry_id == Entry.id,
            or_(
                func.lower(File.filename).like(pat, escape="\\"),
                func.lower(func.coalesce(File.path, "")).like(pat, escape="\\"),
            ),
        )
    )
    return or_(
        func.lower(Entry.summary).like(pat, escape="\\"),
        func.lower(Entry.slug).like(pat, escape="\\"),
        func.lower(cast(Entry.tags, String)).like(pat, escape="\\"),
        file_exists,
    )


def _entry_contains_literal(
    session: Session,
    storage: Any,
    entry: Entry,
    files: list[File],
    needle_lower: str,
) -> bool:
    """Verify whether an entry literally contains `needle_lower` in metadata, filenames, or text files."""
    if needle_lower in (entry.summary or "").lower():
        return True
    if needle_lower in (entry.slug or "").lower():
        return True
    for tag in entry.tags or []:
        if needle_lower in str(tag).lower():
            return True
    for f in files:
        if needle_lower in (f.filename or "").lower():
            return True
        if f.path and needle_lower in f.path.lower():
            return True

    if storage is None:
        return False

    for f in files:
        if f.is_binary:
            continue
        try:
            disk_path = storage.get_disk_path(entry.id, f.filename, f.path)
            if disk_path and disk_path.exists():
                raw = disk_path.read_bytes()
                if needle_lower in raw.decode("utf-8", errors="replace").lower():
                    return True
        except Exception:
            continue
    return False


def search_matching_entry_scores(
    session: Session,
    storage: Any,
    raw_query: str,
    *,
    scoped_ids: set[int] | None = None,
) -> dict[int, float]:
    """Return `{entry_id: relevance_score}` matching all terms in `raw_query`.

    - Never swallows FTS5 errors to return unfiltered results.
    - Combines FTS5 safe quoted matching with SQL substring matching on
      summary/slug/tags/filenames/paths.
    - Verifies literal substrings for quoted phrases and punctuation-bearing
      terms (e.g. `C++`, `0.5.25`, `Forge:`, `release-plan.md`).
    """
    terms = parse_search_terms(raw_query)
    if not terms:
        return {}

    per_term_scores: list[dict[int, float]] = []

    for term, is_phrase in terms:
        term_scores: dict[int, float] = {}
        fts_expr = build_fts5_match_expression(term, is_phrase=is_phrase)

        if fts_expr is not None:
            # BM25 weights: summary(10), tags(5), files(4), slug(8), content(1)
            # SQLite bm25() returns negative numbers where more-negative = better match.
            fts_rows = session.exec(
                text(
                    "SELECT rowid, bm25(entries_fts, 10.0, 5.0, 4.0, 8.0, 1.0) "
                    "FROM entries_fts WHERE entries_fts MATCH :q"
                ),
                params={"q": fts_expr},
            ).all()
            for rowid, rank_val in fts_rows:
                eid = int(rowid)
                if scoped_ids is not None and eid not in scoped_ids:
                    continue
                # Convert negative BM25 into positive relevance boost
                bm25_boost = max(0.0, -float(rank_val or 0.0))
                term_scores[eid] = max(term_scores.get(eid, 0.0), 10.0 + bm25_boost)

        # SQL substring match across metadata & filenames/paths (covers `0.5.25` in
        # `v0.5.25`, partial CJK substrings, filenames/paths, and punctuation-only terms).
        like_stmt = select(Entry.id).where(_literal_like_clause(term))
        if scoped_ids is not None:
            if not scoped_ids:
                return {}
            like_stmt = like_stmt.where(Entry.id.in_(scoped_ids))
        for eid in session.exec(like_stmt).all():
            eid_int = int(eid)
            term_scores[eid_int] = max(term_scores.get(eid_int, 0.0), 15.0)

        if not term_scores:
            return {}
        per_term_scores.append(term_scores)

    # Intersect across all terms (AND semantics)
    matched_ids = set(per_term_scores[0].keys())
    for ts in per_term_scores[1:]:
        matched_ids &= set(ts.keys())
        if not matched_ids:
            return {}

    # Load matched entries & files once for literal verification + field-boost scoring
    entries = session.exec(select(Entry).where(Entry.id.in_(matched_ids))).all()
    files_all = session.exec(select(File).where(File.entry_id.in_(matched_ids))).all()
    files_by_entry: dict[int, list[File]] = {}
    for f in files_all:
        files_by_entry.setdefault(f.entry_id, []).append(f)

    # Terms that require exact literal substring verification
    literal_needles = [
        term.lower()
        for term, is_phrase in terms
        if is_phrase or term_has_significant_punctuation(term)
    ]

    full_query_lower = raw_query.strip().lower()
    final_scores: dict[int, float] = {}

    for entry in entries:
        if entry.id is None:
            continue
        efiles = files_by_entry.get(entry.id, [])
        if literal_needles and not all(
            _entry_contains_literal(session, storage, entry, efiles, needle)
            for needle in literal_needles
        ):
            continue

        score = sum(ts.get(entry.id, 0.0) for ts in per_term_scores)

        # Deterministic field-level relevance boosts
        slug_lower = (entry.slug or "").lower()
        summary_lower = (entry.summary or "").lower()
        if slug_lower == full_query_lower:
            score += 120.0
        elif full_query_lower in slug_lower:
            score += 45.0

        if summary_lower == full_query_lower:
            score += 90.0
        elif full_query_lower in summary_lower:
            score += 40.0
        else:
            for term, _ in terms:
                if term.lower() in summary_lower:
                    score += 15.0

        tags_lower = [str(t).lower() for t in (entry.tags or [])]
        for term, _ in terms:
            tl = term.lower()
            if any(t == tl for t in tags_lower):
                score += 25.0
            elif any(tl in t for t in tags_lower):
                score += 12.0

        for f in efiles:
            fn = (f.filename or "").lower()
            fp = (f.path or "").lower()
            if full_query_lower in fn or (fp and full_query_lower in fp):
                score += 20.0
                break

        final_scores[entry.id] = score

    return final_scores


def authorized_origin_sql_expr(
    *,
    effective_user_id: int | None,
    effective_is_admin: bool,
    is_api_key_auth: bool,
):
    """Return SQLAlchemy predicate for entries whose origin the caller may inspect."""
    if is_api_key_auth or effective_is_admin:
        return literal(True)
    if effective_user_id is None:
        return literal(False)
    return (Entry.owner_id == effective_user_id) | team_visible_expr(effective_user_id)


def build_origin_filter_clauses(
    *,
    effective_user_id: int | None,
    effective_is_admin: bool,
    is_api_key_auth: bool,
    created_by_agent: str | None = None,
    client_type: str | None = None,
    auth_type: str | None = None,
    created_by_credential_id: int | None = None,
) -> list[Any]:
    """Build SQL WHERE clauses for origin filters, enforcing origin authorization."""
    clauses: list[Any] = [
        authorized_origin_sql_expr(
            effective_user_id=effective_user_id,
            effective_is_admin=effective_is_admin,
            is_api_key_auth=is_api_key_auth,
        )
    ]

    if created_by_agent is not None and created_by_agent.strip():
        val = created_by_agent.strip().lower()
        if val == UNKNOWN_ORIGIN_SENTINEL:
            clauses.append(
                text(
                    "COALESCE(TRIM(json_extract(entries.created_by_snapshot, '$.agent_key')), '') = ''"
                )
            )
        else:
            clauses.append(
                text(
                    "LOWER(COALESCE(json_extract(entries.created_by_snapshot, '$.agent_key'), '')) = :origin_agent"
                ).bindparams(origin_agent=val)
            )

    if client_type is not None and client_type.strip():
        val = client_type.strip().lower()
        if val == UNKNOWN_ORIGIN_SENTINEL:
            clauses.append(
                text(
                    "COALESCE(TRIM(json_extract(entries.created_by_snapshot, '$.client_type')), '') = ''"
                )
            )
        else:
            clauses.append(
                text(
                    "LOWER(COALESCE(json_extract(entries.created_by_snapshot, '$.client_type'), '')) = :origin_client"
                ).bindparams(origin_client=val)
            )

    if auth_type is not None and auth_type.strip():
        val = auth_type.strip().lower()
        if val == UNKNOWN_ORIGIN_SENTINEL:
            clauses.append(
                text(
                    "COALESCE(TRIM(COALESCE(entries.created_by_auth_type, "
                    "json_extract(entries.created_by_snapshot, '$.auth_type'))), '') = ''"
                )
            )
        else:
            clauses.append(
                text(
                    "LOWER(COALESCE(entries.created_by_auth_type, "
                    "json_extract(entries.created_by_snapshot, '$.auth_type'), '')) = :origin_auth"
                ).bindparams(origin_auth=val)
            )

    if created_by_credential_id is not None:
        clauses.append(Entry.created_by_credential_id == created_by_credential_id)

    return clauses


def query_origin_filter_options(
    session: Session,
    *,
    effective_user_id: int | None,
    effective_is_admin: bool,
    is_api_key_auth: bool,
    status: str | None = None,
    owner: str | None = None,
    team: str | None = None,
    starred: bool = False,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Aggregate available origin filter values and counts strictly within caller's authorized scope."""
    empty = {
        "clients": [],
        "agents": [],
        "auth_types": [],
        "unknown_client_count": 0,
    }
    if not (is_api_key_auth or effective_is_admin or effective_user_id is not None):
        return empty

    conditions: list[Any] = [
        authorized_origin_sql_expr(
            effective_user_id=effective_user_id,
            effective_is_admin=effective_is_admin,
            is_api_key_auth=is_api_key_auth,
        )
    ]

    # Status scope (aligned with list_entries: starred is mutually exclusive with status/owner)
    if status and not starred:
        conditions.append(Entry.status == status)
        if status == EntryStatus.ARCHIVED.value and not effective_is_admin:
            if effective_user_id is None:
                return empty
            conditions.append(Entry.owner_id == effective_user_id)
    elif not starred:
        conditions.append(Entry.status != EntryStatus.ARCHIVED)

    # Owner scope (mutually exclusive with starred)
    if owner is not None and not starred:
        if owner == "me":
            if effective_user_id is None:
                return empty
            conditions.append(Entry.owner_id == effective_user_id)
        else:
            u = session.exec(select(User).where(func.lower(User.username) == owner.lower())).first()
            if u is None or u.id is None:
                return empty
            conditions.append(Entry.owner_id == u.id)

    # Tags scope (exact match via json_each, aligned with list_entries)
    if tags:
        for idx, tag in enumerate(tags):
            pname = f"origin_tag_{idx}"
            conditions.append(
                text(
                    f"EXISTS (SELECT 1 FROM json_each(entries.tags) WHERE json_each.value = :{pname})"
                ).bindparams(**{pname: tag})
            )

    # Team scope
    if team is not None:
        if effective_user_id is None:
            return empty
        if team == "me":
            conditions.append(team_visible_expr(effective_user_id))
        else:
            t_row = session.exec(select(Team).where(Team.slug == team)).first()
            if t_row is None or not (
                t_row.owner_id == effective_user_id
                or team_membership_exists(session, effective_user_id, t_row.id)
            ):
                return empty
            conditions.append(
                or_(
                    exists(
                        select(1)
                        .select_from(EntryTeamShare)
                        .where(
                            EntryTeamShare.entry_id == Entry.id,
                            EntryTeamShare.team_id == t_row.id,
                        )
                    ),
                    Entry.team_id == t_row.id,
                )
            )

    # Starred scope
    if starred:
        if effective_user_id is None:
            return empty
        conditions.append(
            exists(
                select(1)
                .select_from(EntryStar)
                .where(
                    EntryStar.entry_id == Entry.id,
                    EntryStar.user_id == effective_user_id,
                    EntryStar.tombstone_id.is_(None),
                )
            )
        )

    client_expr = text("LOWER(TRIM(COALESCE(json_extract(entries.created_by_snapshot, '$.client_type'), '')))")
    agent_expr = text("TRIM(COALESCE(json_extract(entries.created_by_snapshot, '$.agent_key'), ''))")
    auth_expr = text(
        "LOWER(TRIM(COALESCE(entries.created_by_auth_type, "
        "json_extract(entries.created_by_snapshot, '$.auth_type'), '')))"
    )

    client_rows = session.exec(
        select(client_expr, func.count())
        .select_from(Entry)
        .where(*conditions)
        .group_by(client_expr)
    ).all()

    clients: list[dict[str, Any]] = []
    unknown_client_count = 0
    for val, cnt in client_rows:
        v = (val or "").strip()
        if not v:
            unknown_client_count += int(cnt)
        else:
            clients.append({"value": v, "count": int(cnt)})
    clients.sort(key=lambda item: (-item["count"], item["value"]))

    agent_rows = session.exec(
        select(agent_expr, func.count())
        .select_from(Entry)
        .where(*conditions)
        .group_by(agent_expr)
    ).all()
    agents = [
        {"value": str(val).strip(), "count": int(cnt)}
        for val, cnt in agent_rows
        if val and str(val).strip()
    ]
    agents.sort(key=lambda item: (-item["count"], item["value"].lower()))

    auth_rows = session.exec(
        select(auth_expr, func.count())
        .select_from(Entry)
        .where(*conditions)
        .group_by(auth_expr)
    ).all()
    auth_types = [
        {"value": str(val).strip(), "count": int(cnt)}
        for val, cnt in auth_rows
        if val and str(val).strip()
    ]
    auth_types.sort(key=lambda item: (-item["count"], item["value"]))

    return {
        "clients": clients,
        "agents": agents,
        "auth_types": auth_types,
        "unknown_client_count": unknown_client_count,
    }
