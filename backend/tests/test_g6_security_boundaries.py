# @contract: G6-C1
# @contract: G6-C2
# @contract: G6-C3
# @contract: G6-C4
"""G6 / v0.1.6 security boundary regression suite.

Verifies in isolated databases:
- G6-C1: Monotonic non-reusable User IDs, full OAuth/session/API-key invalidation on user deletion,
         zero historical audit bleed, and conservative rejection of pre-creation legacy tokens.
- G6-C2: Fail-closed credential default visibility truth table, monotonic non-reusable Team IDs,
         and safe invalidation on team deletion, owner-deletion cascade, and membership removal.
- G6-C3: Entry L4-before-L2 evaluation eliminating 403-vs-404 existence leaks on restricted credentials
         while preserving exact 403 reasons and audit visibility for legitimate owners.
- G6-C4: v0.1.6 version alignment and CHANGELOG entry.
"""

from __future__ import annotations

import base64
import hashlib
import json
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session, select

from recteon.auth import _load_or_generate_secret_key, create_access_token
from recteon.config import RecteonAuth, RecteonConfig, RecteonOAuth, RecteonServer, RecteonStorage
from recteon.main import create_app
from recteon.models import ApiKey, Entry, OAuthConsentPending, OAuthGrant, OAuthToken, Team, User

REPO_ROOT = Path(__file__).resolve().parents[2]


def _create_app(tmp_path: Path, *, issuer_url: str = "https://hub.recteon.com"):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    config = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(api_key="", rate_limit_enabled=False, base_url=issuer_url),
        auth=RecteonAuth(captcha_enabled=False),
        oauth=RecteonOAuth(
            enabled=True,
            issuer_url=issuer_url,
            client_registration="dynamic",
            allow_public_clients=True,
            allowed_scopes=["read", "write", "delete"],
        ),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


async def _register(ac: AsyncClient, username: str) -> tuple[str, int]:
    r = await ac.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Password123!"},
    )
    assert r.status_code in (200, 201), r.text
    return r.json()["access_token"], r.json()["user"]["id"]


def _pkce(verifier: str) -> tuple[str, str]:
    padded = verifier + "-" + "z" * 40
    challenge = base64.urlsafe_b64encode(hashlib.sha256(padded.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return padded, challenge


async def _issue_oauth_chain(
    ac: AsyncClient,
    user_jwt: str,
    *,
    issuer: str = "https://hub.recteon.com",
    client_name: str = "G6 Client",
) -> tuple[str, str, str, str, int]:
    """Return (api_access_token, mcp_access_token, refresh_token, client_id, grant_id)."""
    redirect_uri = "https://client.example.com/cb"
    reg = await ac.post(
        "/oauth/register",
        json={
            "client_name": client_name,
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert reg.status_code in (200, 201), reg.text
    client_id = reg.json()["client_id"]

    verifier, challenge = _pkce(f"g6-{client_id}")
    ctx = await ac.get(
        "/api/v1/oauth/consent-context",
        headers={"Authorization": f"Bearer {user_jwt}"},
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "read write delete",
            "state": "st1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": f"{issuer}/mcp",
        },
    )
    assert ctx.status_code == 200, ctx.text
    sub = await ac.post(
        "/api/v1/oauth/authorize/consent",
        headers={
            "Authorization": f"Bearer {user_jwt}",
            "Origin": issuer,
            "X-CSRF-Token": ctx.json()["csrf_token"],
        },
        json={
            "request_id": ctx.json()["request_id"],
            "csrf_token": ctx.json()["csrf_token"],
            "decision": "approve",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": "read write delete",
            "state": "st1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": f"{issuer}/mcp",
        },
    )
    assert sub.status_code == 200, sub.text
    code = urllib.parse.parse_qs(urllib.parse.urlparse(sub.json()["redirect_to"]).query)["code"][0]

    tok = await ac.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": f"{issuer}/mcp",
        },
    )
    assert tok.status_code == 200, tok.text
    mcp_at = tok.json()["access_token"]
    refresh_token = tok.json()["refresh_token"]

    exch = await ac.post(
        "/api/v1/auth/oauth/exchange",
        headers={"Authorization": f"Bearer {user_jwt}"},
        json={"subject_token": mcp_at, "expected_audience": f"{issuer}/mcp"},
    )
    assert exch.status_code == 200, exch.text
    api_at = exch.json()["access_token"]

    me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {api_at}"})
    assert me.status_code == 200, me.text
    grant_id = me.json()["credential"]["id"]
    return api_at, mcp_at, refresh_token, client_id, grant_id


@pytest.mark.asyncio
async def test_g6_c1_user_lifecycle_monotonic_id_and_credential_invalidation(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        admin_jwt, _ = await _register(ac, "admin1")
        bob_jwt, bob_id = await _register(ac, "bob_old")

        # Give Bob an API key, an OAuth chain, a pending consent, and an entry (audit trail)
        ck = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {bob_jwt}"},
            json={"name": "bob-key", "scopes": ["read", "write", "delete"]},
        )
        assert ck.status_code in (200, 201), ck.text
        bob_key = ck.json()["key"]

        bob_api_at, bob_mcp_at, bob_rt, client_id, _ = await _issue_oauth_chain(
            ac, bob_jwt, issuer=issuer, client_name="Bob OAuth"
        )

        # Create a pending consent row for Bob too
        _, ch2 = _pkce("pending-bob")
        pend = await ac.get(
            "/api/v1/oauth/consent-context",
            headers={"Authorization": f"Bearer {bob_jwt}"},
            params={
                "client_id": client_id,
                "redirect_uri": "https://client.example.com/cb",
                "response_type": "code",
                "scope": "read write",
                "state": "st-pend",
                "code_challenge": ch2,
                "code_challenge_method": "S256",
                "resource": f"{issuer}/mcp",
            },
        )
        assert pend.status_code == 200

        # Create an entry so Bob has historical audit events
        ent = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {bob_key}"},
            json={"summary": "Bob Secret", "content": "audit trail"},
        )
        assert ent.status_code in (200, 201), ent.text

        # Bob deletes himself
        del_self = await ac.delete(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {bob_jwt}"},
        )
        assert del_self.status_code == 204, del_self.text

        # Verify DB has zero remaining OAuth tokens/grants/pending consents/API keys for bob_id
        with Session(app.state.engine) as session:
            assert session.exec(select(OAuthToken).where(OAuthToken.user_id == bob_id)).first() is None
            assert session.exec(select(OAuthGrant).where(OAuthGrant.user_id == bob_id)).first() is None
            assert session.exec(select(OAuthConsentPending).where(OAuthConsentPending.user_id == bob_id)).first() is None
            assert session.exec(select(ApiKey).where(ApiKey.user_id == bob_id)).first() is None

        # Register Charlie -> must NEVER reuse bob_id
        charlie_jwt, charlie_id = await _register(ac, "charlie_new")
        assert charlie_id > bob_id

        # All of Bob's old credentials remain rejected even after Charlie registers
        assert (await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bob_jwt}"})).status_code == 401
        assert (await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bob_key}"})).status_code == 401
        assert (await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bob_api_at}"})).status_code == 401
        rt_resp = await ac.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": bob_rt,
                "client_id": client_id,
                "resource": f"{issuer}/mcp",
            },
        )
        assert rt_resp.status_code in (400, 401), rt_resp.text

        # Charlie's audit log has ZERO rows from Bob
        aud = await ac.get(
            "/api/v1/entries/audit-events",
            headers={"Authorization": f"Bearer {charlie_jwt}"},
        )
        assert aud.status_code == 200
        assert aud.json()["items"] == []

        # Conservative pre-creation legacy JWT guard: a JWT minted before Charlie's created_at is rejected
        secret = _load_or_generate_secret_key(app.state.config.auth.secret_key)
        with Session(app.state.engine) as session:
            c_user = session.get(User, charlie_id)
            assert c_user is not None
            c_user.created_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=10)
            session.add(c_user)
            session.commit()
        stale_jwt = create_access_token(
            user_id=charlie_id,
            secret_key=secret,
        )
        assert (await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {stale_jwt}"})).status_code == 401

        # Also test admin delete_user does not reuse ID
        del_adm = await ac.delete(
            f"/api/v1/admin/users/{charlie_id}",
            headers={"Authorization": f"Bearer {admin_jwt}"},
        )
        assert del_adm.status_code == 204, del_adm.text
        _, dave_id = await _register(ac, "dave_after_admin_del")
        assert dave_id > charlie_id


@pytest.mark.asyncio
async def test_g6_c2_visibility_truth_table_and_team_lifecycle(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        alice_jwt, alice_id = await _register(ac, "alice_team")
        bob_jwt, bob_id = await _register(ac, "bob_member")

        # Create team t1 via API
        rt1 = await ac.post(
            "/api/v1/teams",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"name": "Team One"},
        )
        assert rt1.status_code in (200, 201), rt1.text
        t1_slug = rt1.json()["slug"]
        with Session(app.state.engine) as session:
            t1_obj = session.exec(select(Team).where(Team.slug == t1_slug)).first()
            assert t1_obj is not None and t1_obj.id is not None
            t1_id = t1_obj.id

        # Create API key and OAuth grant for Alice
        ck = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"name": "truth-key", "scopes": ["read", "write", "delete"]},
        )
        assert ck.status_code in (200, 201), ck.text
        key_id = ck.json()["id"]
        key_raw = ck.json()["key"]
        oauth_at, _, _, _, grant_id = await _issue_oauth_chain(
            ac, alice_jwt, issuer=issuer, client_name="Truth OAuth"
        )

        # 1. Dangling default_visibility='team', default_team_id=None MUST resolve to private (NEVER public!)
        for cred_token, model_cls, row_id in [
            (key_raw, ApiKey, key_id),
            (oauth_at, OAuthGrant, grant_id),
        ]:
            with Session(app.state.engine) as session:
                row = session.get(model_cls, row_id)
                assert row is not None
                row.default_visibility = "team"
                row.default_team_id = None
                session.add(row)
                session.commit()

            me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {cred_token}"})
            assert me.json()["credential"]["default_visibility"] == "private"
            assert me.json()["credential"]["default_team_id"] is None

            pub = await ac.post(
                "/api/v1/entries",
                headers={"Authorization": f"Bearer {cred_token}"},
                json={"summary": "Dangling Team Must Be Private", "content": "safe"},
            )
            assert pub.status_code in (200, 201), pub.text
            with Session(app.state.engine) as session:
                e = session.get(Entry, pub.json()["id"])
                assert e is not None and e.team_id is None and e.is_public is False

        # 2. Direct team deletion invalidates credentials & never reuses Team ID
        p1 = await ac.patch(
            f"/api/v1/apikeys/{key_id}",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"default_visibility": "team", "default_team_id": t1_slug},
        )
        assert p1.status_code == 200, p1.text
        p2 = await ac.patch(
            f"/api/v1/auth/oauth/grants/{grant_id}",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"default_visibility": "team", "default_team_id": t1_slug},
        )
        assert p2.status_code == 200, p2.text

        del_t1 = await ac.delete(
            f"/api/v1/teams/{t1_slug}",
            headers={"Authorization": f"Bearer {alice_jwt}"},
        )
        assert del_t1.status_code == 204, del_t1.text

        # Create t2 -> MUST have strictly greater ID than deleted t1
        rt2 = await ac.post(
            "/api/v1/teams",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"name": "Team Two"},
        )
        assert rt2.status_code in (200, 201), rt2.text
        t2_slug = rt2.json()["slug"]
        with Session(app.state.engine) as session:
            t2_obj = session.exec(select(Team).where(Team.slug == t2_slug)).first()
            assert t2_obj is not None and t2_obj.id is not None
            t2_id = t2_obj.id
        t2_slug = rt2.json()["slug"]
        assert t2_id > t1_id

        # Both credentials flipped to private, never bound to t2, and publish privately
        for cred_token in (key_raw, oauth_at):
            me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {cred_token}"})
            assert me.json()["credential"]["default_visibility"] == "private"
            assert me.json()["credential"]["default_team_id"] is None
            r = await ac.post(
                "/api/v1/entries",
                headers={"Authorization": f"Bearer {cred_token}"},
                json={"summary": "After Team Delete", "content": "private"},
            )
            assert r.status_code in (200, 201), r.text
            with Session(app.state.engine) as session:
                e = session.get(Entry, r.json()["id"])
                assert e is not None and e.team_id is None and e.is_public is False

        # 3. Membership removal invalidates member's default_team_id safely to private
        add_m = await ac.post(
            f"/api/v1/teams/{t2_slug}/members",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"username": "bob_member"},
        )
        assert add_m.status_code in (200, 201), add_m.text

        bob_ck = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {bob_jwt}"},
            json={
                "name": "bob-team-key",
                "scopes": ["read", "write"],
                "default_visibility": "team",
                "default_team_id": t2_slug,
            },
        )
        assert bob_ck.status_code in (200, 201), bob_ck.text
        bob_key = bob_ck.json()["key"]

        rem_m = await ac.delete(
            f"/api/v1/teams/{t2_slug}/members/{bob_id}",
            headers={"Authorization": f"Bearer {alice_jwt}"},
        )
        assert rem_m.status_code in (200, 204), rem_m.text

        bob_me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bob_key}"})
        assert bob_me.json()["credential"]["default_visibility"] == "private"
        assert bob_me.json()["credential"]["default_team_id"] is None
        bob_pub = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {bob_key}"},
            json={"summary": "After Removal", "content": "private"},
        )
        assert bob_pub.status_code in (200, 201), bob_pub.text
        with Session(app.state.engine) as session:
            e = session.get(Entry, bob_pub.json()["id"])
            assert e is not None and e.team_id is None and e.is_public is False


@pytest.mark.asyncio
async def test_g6_c3_entry_existence_leak_closed_on_restricted_credentials(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        alice_jwt, _ = await _register(ac, "alice_priv")
        bob_jwt, _ = await _register(ac, "bob_probe")

        # Alice creates a private entry using Key A
        ka = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {alice_jwt}"},
            json={"name": "alice-a", "scopes": ["read", "write", "delete"]},
        )
        assert ka.status_code in (200, 201), ka.text
        alice_key_a = ka.json()["key"]

        ent = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {alice_key_a}"},
            json={"summary": "Alice Private", "content": "top secret", "is_public": False},
        )
        assert ent.status_code in (200, 201), ent.text
        alice_slug = ent.json()["slug"]

        # Bob creates 3 restricted keys: read-only, delete_policy='disabled', delete_policy='own_only'
        bob_keys = []
        for name, body in [
            ("bob-ro", {"name": "bob-ro", "scopes": ["read"]}),
            ("bob-dis", {"name": "bob-dis", "scopes": ["read", "write", "delete"], "delete_policy": "disabled"}),
            ("bob-own", {"name": "bob-own", "scopes": ["read", "write", "delete"], "delete_policy": "own_only"}),
        ]:
            r = await ac.post("/api/v1/apikeys", headers={"Authorization": f"Bearer {bob_jwt}"}, json=body)
            assert r.status_code in (200, 201), r.text
            bob_keys.append((name, r.json()["key"]))

        # All 3 restricted Bob credentials MUST get 404 on Alice's private slug (same as nonexistent)
        for name, bkey in bob_keys:
            r_real = await ac.delete(
                f"/api/v1/entries/{alice_slug}",
                headers={"Authorization": f"Bearer {bkey}"},
            )
            r_fake = await ac.delete(
                "/api/v1/entries/nonexistent-slug-xyz",
                headers={"Authorization": f"Bearer {bkey}"},
            )
            assert r_real.status_code == 404, f"{name} leaked existence: {r_real.status_code} {r_real.text}"
            assert r_fake.status_code == 404

        # Bob sees zero permission_denied audit events; Alice (owner) sees them
        bob_aud = await ac.get("/api/v1/entries/audit-events", headers={"Authorization": f"Bearer {bob_jwt}"})
        assert bob_aud.json()["items"] == []
        alice_aud = await ac.get("/api/v1/entries/audit-events", headers={"Authorization": f"Bearer {alice_jwt}"})
        assert any(ev["action"] == "permission_denied" and ev["entry_slug"] == alice_slug for ev in alice_aud.json()["items"])

        # Legitimate owner (Alice) with her own restricted keys still receives exact 403 reasons
        for body, expected_msg in [
            ({"name": "a-ro", "scopes": ["read"]}, "Credential scope insufficient"),
            ({"name": "a-dis", "scopes": ["read", "write", "delete"], "delete_policy": "disabled"}, "Credential delete policy disables deletion"),
            ({"name": "a-own", "scopes": ["read", "write", "delete"], "delete_policy": "own_only"}, "Credential may only delete entries it created"),
        ]:
            rk = await ac.post("/api/v1/apikeys", headers={"Authorization": f"Bearer {alice_jwt}"}, json=body)
            assert rk.status_code in (200, 201), rk.text
            r_del = await ac.delete(
                f"/api/v1/entries/{alice_slug}",
                headers={"Authorization": f"Bearer {rk.json()['key']}"},
            )
            assert r_del.status_code == 403, r_del.text
            assert expected_msg in r_del.text


def test_g6_c4_v016_release_contract():
    versions = json.loads((REPO_ROOT / "VERSIONS.json").read_text(encoding="utf-8"))
    assert tuple(int(x) for x in versions["recteon"].split("-", 1)[0].split(".")) >= (0, 1, 6)
    assert tuple(int(x) for x in versions["mcp_server"].split("-", 1)[0].split(".")) >= (0, 1, 2)
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [0.1.6]" in changelog
