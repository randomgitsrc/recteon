"""TPV0107 P3 (L2-bypass fix) — teams/shares/stars routes must enforce L2 credential scopes.

Regression guard for the P4 gap where `api/{teams,shares,stars}.py` passed only
`current_user.id` to their services: the services then fell back to a synthetic
`SESSION_JWT` credential (full scopes), so `decide()`'s L2 layer always passed
and an OAuth access token with no/insufficient scope reached every team, share
and star operation (I1 violation).

Scope assignment under test follows P2's endpoint matrix (13 routes):
read = GET /teams, GET /teams/{slug}, GET /stars;
write = POST /teams, PATCH /teams/{slug}, POST/DELETE members, POST leave, DELETE /stars;
delete = DELETE /teams/{slug}; share = POST/GET shares, POST shares/revoke.

Covers:
- empty-scope OAuth token -> 403 on all 13 routes (I2 default deny);
- `read`-only OAuth token -> 403 on every write/share/delete route while still
  200 on the read routes (I1: a scope that is present but insufficient denies);
- reverse control: the same operations with SESSION_JWT keep 200/201/204 and
  `_fallback_credential` (CLI/internal path) stays full-authority.

[PROD_NOT_TOUCHED] — isolated tmp_path create_app instances only.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlmodel import Session, select

from recteon.main import create_app


def _create_isolated_app(tmp_path: Path):
    from recteon.config import (
        RecteonAuth,
        RecteonConfig,
        RecteonOAuth,
        RecteonServer,
        RecteonStorage,
    )

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    config = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(api_key="", rate_limit_enabled=False, base_url="http://test"),
        auth=RecteonAuth(captcha_enabled=False),
        oauth=RecteonOAuth(enabled=True, allow_public_clients=True),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


async def _register_user(client: AsyncClient, username: str, password: str = "testpass123") -> dict:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 201, f"register {username} failed: {resp.status_code} {resp.text}"
    return resp.json()


def _issue_oauth_token(app, *, user_id: int, scopes: list[str]) -> str:
    """Issue a real at_ access token (DB-backed OAuthToken + active OAuthGrant)."""
    from recteon.auth import _load_or_generate_secret_key
    from recteon.models import OAuthClient, OAuthGrant, OAuthToken

    config = app.state.config
    secret = _load_or_generate_secret_key(config.auth.secret_key)
    issuer = getattr(config.oauth, "issuer_url", "") or "http://test"
    now = datetime.now(timezone.utc)
    exp = now + timedelta(hours=1)
    payload = {
        "sub": str(user_id),
        "aud": "recteon-api",
        "iss": issuer,
        "iat": now,
        "exp": exp,
        "typ": "oauth_access",
        "scope": " ".join(scopes) if scopes else "",
    }
    raw_token = f"at_{jwt.encode(payload, secret, algorithm='HS256')}"

    with Session(app.state.engine) as session:
        client_row = session.exec(
            select(OAuthClient).where(OAuthClient.client_id == "l2-test-client")
        ).first()
        if client_row is None:
            client_row = OAuthClient(
                client_id="l2-test-client",
                client_name="L2 Bypass Test Client",
                redirect_uris=["http://127.0.0.1:8891/callback"],
                grant_types=["authorization_code"],
                token_endpoint_auth_method="none",
            )
            session.add(client_row)
            session.commit()
            session.refresh(client_row)

        grant_row = OAuthGrant(
            user_id=user_id,
            client_id=client_row.client_id,
            scopes=" ".join(scopes),
        )
        session.add(grant_row)
        session.commit()
        session.refresh(grant_row)

        session.add(
            OAuthToken(
                grant_id=grant_row.id,
                token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
                token_type="access",
                expires_at=exp.replace(tzinfo=None),
            )
        )
        session.commit()
    return raw_token


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


_READ_SCOPE_ROUTES = [
    ("GET", "/api/v1/teams"),
    ("GET", "/api/v1/teams/{team}"),
    ("GET", "/api/v1/stars"),
]

_WRITE_SCOPE_ROUTES = [
    ("POST", "/api/v1/teams"),
    ("PATCH", "/api/v1/teams/{team}"),
    ("POST", "/api/v1/teams/{team}/members"),
    ("DELETE", "/api/v1/teams/{team}/members/{member}"),
    ("POST", "/api/v1/teams/{team}/leave"),
    ("DELETE", "/api/v1/stars"),
]

_SHARE_SCOPE_ROUTES = [
    ("POST", "/api/v1/entries/{entry}/shares"),
    ("GET", "/api/v1/entries/{entry}/shares"),
    ("POST", "/api/v1/entries/{entry}/shares/revoke"),
]

_DELETE_SCOPE_ROUTES = [
    ("DELETE", "/api/v1/teams/{team}"),
]

# Bodies used only to reach the authorization gate (denied requests never mutate).
_DENY_BODIES: dict[tuple[str, str], dict | None] = {
    ("POST", "/api/v1/teams"): {"name": "L2 Denied Team"},
    ("PATCH", "/api/v1/teams/{team}"): {"name": "L2 Denied Rename"},
    ("POST", "/api/v1/teams/{team}/members"): {"username": "l2member"},
    ("POST", "/api/v1/entries/{entry}/shares"): {"expires_in": "7d"},
    ("POST", "/api/v1/entries/{entry}/shares/revoke"): {"share_ids": [1]},
    ("DELETE", "/api/v1/stars"): {"entry_ids": [999999]},
}


async def _probe(ac: AsyncClient, method: str, path: str, body, headers: dict[str, str]):
    if body is None:
        return await ac.request(method, path, headers=headers)
    return await ac.request(method, path, json=body, headers=headers)


async def _build_fixture(ac: AsyncClient) -> dict:
    """Owner + member users, one team owned by the owner, one private entry."""
    owner = await _register_user(ac, "l2owner")
    ac.cookies.clear()
    member = await _register_user(ac, "l2member")
    ac.cookies.clear()

    owner_hdr = _bearer(owner["access_token"])
    team_resp = await ac.post("/api/v1/teams", json={"name": "L2 Team"}, headers=owner_hdr)
    assert team_resp.status_code == 201, team_resp.text

    entry_resp = await ac.post(
        "/api/v1/entries",
        json={"summary": "L2 private entry", "slug": "l2-private-entry", "is_public": False},
        headers=owner_hdr,
    )
    assert entry_resp.status_code == 201, entry_resp.text

    return {
        "owner": owner,
        "member": member,
        "owner_hdr": owner_hdr,
        "member_hdr": _bearer(member["access_token"]),
        "team_slug": team_resp.json()["slug"],
        "entry_slug": "l2-private-entry",
    }


def _format(path: str, fx: dict) -> str:
    return path.format(
        team=fx["team_slug"],
        entry=fx["entry_slug"],
        member=fx["member"]["user"]["id"],
    )


_ALL_ROUTES = (
    _READ_SCOPE_ROUTES + _WRITE_SCOPE_ROUTES + _SHARE_SCOPE_ROUTES + _DELETE_SCOPE_ROUTES
)


@pytest.mark.asyncio
async def test_l2_empty_scope_oauth_denied_on_all_13_routes(tmp_path: Path):
    """I2: an empty-scope OAuth token is denied (403) by every team/share/star route."""
    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        fx = await _build_fixture(ac)
        empty_hdr = _bearer(
            _issue_oauth_token(app, user_id=fx["owner"]["user"]["id"], scopes=[])
        )

        # sanity: the token itself is valid — it authenticates on an account endpoint
        assert (await ac.get("/api/v1/auth/me", headers=empty_hdr)).status_code == 200

        for method, path_tpl in _ALL_ROUTES:
            path = _format(path_tpl, fx)
            body = _DENY_BODIES.get((method, path_tpl))
            resp = await _probe(ac, method, path, body, empty_hdr)
            assert resp.status_code == 403, (
                f"{method} {path} with empty-scope OAuth token: expected 403 (L2 deny), "
                f"got {resp.status_code} — route bypasses decide()'s L2 layer"
            )

        assert len(_ALL_ROUTES) == 13, f"expected 13 routes probed, got {len(_ALL_ROUTES)}"


@pytest.mark.asyncio
async def test_l2_read_scope_denied_on_write_share_delete_allowed_on_reads(tmp_path: Path):
    """I1: read scope suffices for reads, is insufficient for write/share/delete."""
    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        fx = await _build_fixture(ac)
        read_hdr = _bearer(
            _issue_oauth_token(app, user_id=fx["owner"]["user"]["id"], scopes=["read"])
        )

        for method, path_tpl in _WRITE_SCOPE_ROUTES + _SHARE_SCOPE_ROUTES + _DELETE_SCOPE_ROUTES:
            path = _format(path_tpl, fx)
            body = _DENY_BODIES.get((method, path_tpl))
            resp = await _probe(ac, method, path, body, read_hdr)
            assert resp.status_code == 403, (
                f"{method} {path} with read-only OAuth token: expected 403 (L2 deny), "
                f"got {resp.status_code}"
            )

        for method, path_tpl in _READ_SCOPE_ROUTES:
            path = _format(path_tpl, fx)
            resp = await _probe(ac, method, path, None, read_hdr)
            assert resp.status_code == 200, (
                f"{method} {path} with read-only OAuth token: expected 200 "
                f"(read scope is sufficient), got {resp.status_code}: {resp.text}"
            )


@pytest.mark.asyncio
async def test_l2_fix_keeps_session_jwt_full_authority(tmp_path: Path):
    """Reverse control: SESSION_JWT stays full-scope — web users are not locked out."""
    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        fx = await _build_fixture(ac)
        owner_hdr = fx["owner_hdr"]
        member_id = fx["member"]["user"]["id"]

        # teams: create -> read -> rename -> members -> self-exit -> delete
        created = await ac.post("/api/v1/teams", json={"name": "L2 JWT Team"}, headers=owner_hdr)
        assert created.status_code == 201, created.text
        slug = created.json()["slug"]

        assert (await ac.get("/api/v1/teams", headers=owner_hdr)).status_code == 200
        assert (await ac.get(f"/api/v1/teams/{slug}", headers=owner_hdr)).status_code == 200

        renamed = await ac.patch(
            f"/api/v1/teams/{slug}", json={"name": "L2 JWT Renamed"}, headers=owner_hdr
        )
        assert renamed.status_code == 200, renamed.text

        added = await ac.post(
            f"/api/v1/teams/{slug}/members", json={"username": "l2member"}, headers=owner_hdr
        )
        assert added.status_code == 201, added.text

        # member read (N10) and member self-exit
        assert (await ac.get(f"/api/v1/teams/{slug}", headers=fx["member_hdr"])).status_code == 200
        left = await ac.post(f"/api/v1/teams/{slug}/leave", headers=fx["member_hdr"])
        assert left.status_code == 200, left.text

        readded = await ac.post(
            f"/api/v1/teams/{slug}/members", json={"username": "l2member"}, headers=owner_hdr
        )
        assert readded.status_code == 201, readded.text
        removed = await ac.delete(f"/api/v1/teams/{slug}/members/{member_id}", headers=owner_hdr)
        assert removed.status_code == 200, removed.text

        # stars: list + batch remove
        assert (await ac.get("/api/v1/stars", headers=owner_hdr)).status_code == 200
        batch = await ac.request(
            "DELETE", "/api/v1/stars", json={"entry_ids": [999999]}, headers=owner_hdr
        )
        assert batch.status_code == 200, batch.text

        # shares: create -> list -> revoke
        share_resp = await ac.post(
            f"/api/v1/entries/{fx['entry_slug']}/shares",
            json={"expires_in": "7d"},
            headers=owner_hdr,
        )
        assert share_resp.status_code == 201, share_resp.text
        share_id = share_resp.json()["id"]

        listed = await ac.get(f"/api/v1/entries/{fx['entry_slug']}/shares", headers=owner_hdr)
        assert listed.status_code == 200, listed.text
        assert listed.json()["total"] == 1

        revoked = await ac.post(
            f"/api/v1/entries/{fx['entry_slug']}/shares/revoke",
            json={"share_ids": [share_id]},
            headers=owner_hdr,
        )
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["revoked_count"] == 1

        # team delete last
        assert (await ac.delete(f"/api/v1/teams/{slug}", headers=owner_hdr)).status_code == 204


@pytest.mark.asyncio
async def test_l2_fallback_credential_path_still_works_for_internal_callers(tmp_path: Path):
    """`_fallback_credential` (CLI/internal path) is retained and still full-authority."""
    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        fx = await _build_fixture(ac)
        owner_id = fx["owner"]["user"]["id"]

        team_service = app.state.team_service
        star_service = app.state.star_service

        # no credential passed -> service falls back to a session-equivalent credential
        teams = team_service.list_teams(owner_id)
        assert teams.owned and teams.owned[0].slug == fx["team_slug"]
        assert team_service.get_team(fx["team_slug"], owner_id).slug == fx["team_slug"]

        stars = star_service.list_starred(owner_id)
        assert stars.total == 0
        assert star_service.unstar_batch(owner_id, [999999]) == 0

    with Session(app.state.engine) as session:
        from recteon.services.star_service import _fallback_credential

        cred = _fallback_credential(session, owner_id)
        assert cred is not None
        assert cred.kind.value == "SESSION_JWT"
        assert cred.scopes == frozenset({"read", "write", "share", "delete"})
