"""Tests for G4 T004: credential identity propagation, origin stamping, audit events, and default policies."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session, select

from recteon.config import RecteonAuth, RecteonConfig, RecteonOAuth, RecteonServer, RecteonStorage
from recteon.main import create_app
from recteon.models import ApiKey, Entry, EntryAuditEvent, OAuthGrant, Team, TeamMember
from recteon.security.credential import sanitize_mcp_tool_name


def _make_pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _create_app(tmp_path: Path, *, issuer_url: str = "https://hub.recteon.com"):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    config = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(
            api_key="",
            rate_limit_enabled=False,
            base_url=issuer_url,
        ),
        auth=RecteonAuth(captcha_enabled=False),
        oauth=RecteonOAuth(
            enabled=True,
            issuer_url=issuer_url,
            client_registration="dynamic",
            allow_public_clients=True,
        ),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


async def _register_user(ac: AsyncClient, username: str = "alice", password: str = "password123") -> tuple[str, int]:
    resp = await ac.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password},
    )
    assert resp.status_code in (200, 201), resp.text
    data = resp.json()
    return data["access_token"], data["user"]["id"]


async def _create_api_key(ac: AsyncClient, jwt_token: str, name: str = "codex-key") -> tuple[int, str]:
    resp = await ac.post(
        "/api/v1/apikeys",
        headers={"Authorization": f"Bearer {jwt_token}"},
        json={"name": name},
    )
    assert resp.status_code in (200, 201), resp.text
    data = resp.json()
    return data["id"], data.get("key") or data["api_key"]


async def _issue_oauth_token(
    ac: AsyncClient,
    user_jwt: str,
    *,
    issuer: str = "https://hub.recteon.com",
    client_name: str = "Gemini Connected App",
    scope: str = "read write",
) -> tuple[str, str]:
    """Register an OAuth client via DCR, authorize with PKCE consent flow, and exchange code for access token."""
    redirect_uri = "https://chatgpt.com/connector_platform_oauth_redirect"
    reg = await ac.post(
        "/oauth/register",
        json={
            "client_name": client_name,
            "redirect_uris": [redirect_uri],
            "token_endpoint_auth_method": "none",
        },
    )
    assert reg.status_code == 201, reg.text
    client_id = reg.json()["client_id"]

    verifier = "verifier-" + "x" * 40
    challenge = _make_pkce_challenge(verifier)
    headers = {"Authorization": f"Bearer {user_jwt}", "Origin": issuer}

    ctx_resp = await ac.get(
        "/api/v1/oauth/consent-context",
        headers=headers,
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope,
            "state": "g4-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    assert ctx_resp.status_code == 200, ctx_resp.text
    csrf_token = ctx_resp.json()["csrf_token"]

    consent_resp = await ac.post(
        "/api/v1/oauth/authorize/consent",
        headers={**headers, "X-CSRF-Token": csrf_token},
        json={
            "decision": "approve",
            "client_id": client_id,
            "state": "g4-state",
        },
    )
    assert consent_resp.status_code == 200, consent_resp.text
    redirect_to = consent_resp.json()["redirect_to"]
    code = parse_qs(urlparse(redirect_to).query)["code"][0]

    tok = await ac.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert tok.status_code == 200, tok.text
    return tok.json()["access_token"], client_id


@pytest.mark.asyncio
async def test_oauth_exchange_carries_cid_ctype_and_revoked_grant_fails(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_jwt, user_id = await _register_user(ac, "alice")
        oauth_access_token, _client_id = await _issue_oauth_token(ac, user_jwt)

        with Session(app.state.engine) as session:
            grant = session.exec(select(OAuthGrant).where(OAuthGrant.user_id == user_id)).first()
            assert grant is not None
            grant.client_type = "gemini_mcp"
            grant.agent_key = "gemini-prod"
            grant.display_label = "Gemini Live"
            session.add(grant)
            session.commit()
            grant_id = grant.id

        # Exchange returns JWT carrying cid and ctype (authenticated as non-OAuth caller)
        ex = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"subject_token": oauth_access_token},
        )
        assert ex.status_code == 200, ex.text
        ex_data = ex.json()
        exchanged_jwt = ex_data["access_token"]
        payload_b64 = exchanged_jwt.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")))
        assert claims.get("cid") == grant_id
        assert claims.get("ctype") == "gemini_mcp"

        # Mismatched cid in resolve_access_token must fail closed
        from types import SimpleNamespace

        from recteon.oauth.store import resolve_access_token

        fake_request = SimpleNamespace(app=app)
        forged_token = app.state.oauth_store.generate_access_token(
            client=SimpleNamespace(client_id=_client_id),
            user=SimpleNamespace(id=user_id),
            scope="read write",
            issuer=issuer,
            credential_id=grant_id + 999,
            client_type="gemini_mcp",
        )
        assert resolve_access_token(fake_request, forged_token) is None

        # Revoke grant: exchange and API requests must immediately return 401
        with Session(app.state.engine) as session:
            grant = session.get(OAuthGrant, grant_id)
            assert grant is not None
            from datetime import datetime, timezone

            grant.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
            session.add(grant)
            session.commit()

        ex_revoked = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"subject_token": oauth_access_token},
        )
        assert ex_revoked.status_code == 401

        create_revoked = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {exchanged_jwt}"},
            json={"summary": "should fail", "content": "nope"},
        )
        assert create_revoked.status_code == 401


@pytest.mark.asyncio
async def test_api_key_origin_stamping_audit_events_and_declared_context_isolation(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_jwt, user_id = await _register_user(ac, "alice")
        other_jwt, _other_id = await _register_user(ac, "bob")

        key1_id, key1_raw = await _create_api_key(ac, user_jwt, name="agent-a")
        key2_id, key2_raw = await _create_api_key(ac, user_jwt, name="agent-b")

        with Session(app.state.engine) as session:
            k1 = session.get(ApiKey, key1_id)
            k2 = session.get(ApiKey, key2_id)
            assert k1 is not None and k2 is not None
            k1.agent_key = "codex-work"
            k1.display_label = "Codex Work"
            k1.client_type = "api_key_agent"
            k2.agent_key = "claude-review"
            k2.display_label = "Claude Review"
            k2.client_type = "api_key_agent"
            session.add(k1)
            session.add(k2)
            session.commit()

        # Create entry via key1 with spoofed declared_context & X-Recteon-MCP-Tool
        cr = await ac.post(
            "/api/v1/entries",
            headers={
                "Authorization": f"Bearer {key1_raw}",
                "X-Recteon-MCP-Tool": "create_entry",
                "X-Request-Id": "req-create-1",
            },
            json={
                "summary": "Origin Test",
                "content": "hello world",
                "declared_context": {
                    "auth_type": "session",
                    "agent_key": "spoofed-agent",
                    "verified": True,
                },
                "client_ref": "chat-session-42",
            },
        )
        assert cr.status_code in (200, 201), cr.text
        slug = cr.json()["slug"]
        entry_id = cr.json()["id"]

        with Session(app.state.engine) as session:
            entry = session.get(Entry, entry_id)
            assert entry is not None
            assert entry.created_by_auth_type == "api_key"
            assert entry.created_by_credential_id == key1_id
            assert entry.created_by_snapshot is not None
            assert entry.created_by_snapshot["agent_key"] == "codex-work"
            assert entry.created_by_snapshot["display_label"] == "Codex Work"
            assert entry.created_by_snapshot["auth_type"] == "api_key"
            assert entry.created_by_snapshot["credential_id"] == key1_id
            # declared_context is isolated and marked unverified
            assert entry.declared_context is not None
            assert entry.declared_context["verified"] is False
            assert entry.declared_context["client_ref"] == "chat-session-42"
            assert entry.declared_context["agent_key"] == "spoofed-agent"

            k1 = session.get(ApiKey, key1_id)
            assert k1 is not None
            assert k1.last_used_at is not None
            assert k1.last_tool_name == "create_entry"

        # Update via key2: created_by_* stays immutable, updated_by_* changes to key2
        up = await ac.patch(
            f"/api/v1/entries/{slug}",
            headers={
                "Authorization": f"Bearer {key2_raw}",
                "X-Recteon-MCP-Tool": "update_entry",
                "X-Request-Id": "req-update-1",
            },
            json={
                "summary": "Origin Test Updated",
                "client_ref": "chat-session-99",
            },
        )
        assert up.status_code == 200, up.text

        # Archive
        ar = await ac.patch(
            f"/api/v1/entries/{slug}",
            headers={
                "Authorization": f"Bearer {key2_raw}",
                "X-Recteon-MCP-Tool": "archive_entry",
            },
            json={"status": "archived"},
        )
        assert ar.status_code == 200, ar.text

        # Restore
        rs = await ac.patch(
            f"/api/v1/entries/{slug}",
            headers={
                "Authorization": f"Bearer {key2_raw}",
                "X-Recteon-MCP-Tool": "restore_entry",
            },
            json={"status": "active"},
        )
        assert rs.status_code == 200, rs.text

        # Visibility change (global default on create is is_public=True)
        vc = await ac.patch(
            f"/api/v1/entries/{slug}",
            headers={
                "Authorization": f"Bearer {key2_raw}",
                "X-Recteon-MCP-Tool": "set_visibility",
            },
            json={"is_public": False},
        )
        assert vc.status_code == 200, vc.text

        # Permission denied by another user (bob)
        pd = await ac.patch(
            f"/api/v1/entries/{slug}",
            headers={"Authorization": f"Bearer {other_jwt}"},
            json={"summary": "hijack"},
        )
        assert pd.status_code in (403, 404)

        with Session(app.state.engine) as session:
            entry = session.get(Entry, entry_id)
            assert entry is not None
            # created_by_* immutable!
            assert entry.created_by_credential_id == key1_id
            assert entry.created_by_snapshot["agent_key"] == "codex-work"
            # updated_by_* stamped with key2
            assert entry.updated_by_auth_type == "api_key"
            assert entry.updated_by_credential_id == key2_id
            assert entry.updated_by_snapshot["agent_key"] == "claude-review"

            k2 = session.get(ApiKey, key2_id)
            assert k2 is not None
            assert k2.last_used_at is not None
            assert k2.last_tool_name == "set_visibility"

        # Delete via key2: audit event survives entry deletion
        dl = await ac.delete(
            f"/api/v1/entries/{slug}",
            headers={
                "Authorization": f"Bearer {key2_raw}",
                "X-Recteon-MCP-Tool": "delete_entry",
                "X-Request-Id": "req-delete-1",
            },
        )
        assert dl.status_code == 200, dl.text

        with Session(app.state.engine) as session:
            events = session.exec(
                select(EntryAuditEvent)
                .where(EntryAuditEvent.entry_id == entry_id)
                .order_by(EntryAuditEvent.id)
            ).all()
            actions = [e.action for e in events]
            assert actions == [
                "create",
                "update",
                "archive",
                "restore",
                "visibility_change",
                "permission_denied",
                "delete",
            ]
            assert events[0].mcp_tool_name == "create_entry"
            assert events[0].request_id == "req-create-1"
            assert events[0].declared_session_ref == "chat-session-42"
            assert events[0].actor_credential_id == key1_id
            assert events[-1].action == "delete"
            assert events[-1].mcp_tool_name == "delete_entry"
            assert events[-1].actor_credential_id == key2_id


@pytest.mark.asyncio
async def test_default_policy_precedence_and_idempotency_preserves_origin(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_jwt, user_id = await _register_user(ac, "alice")
        key_id, key_raw = await _create_api_key(ac, user_jwt, name="defaults-key")

        # Create a team owned by alice
        with Session(app.state.engine) as session:
            team = Team(name="Alpha", slug="alpha", owner_id=user_id)
            session.add(team)
            session.flush()
            session.add(TeamMember(team_id=team.id, user_id=user_id, role="owner"))
            k = session.get(ApiKey, key_id)
            assert k is not None
            k.default_team_id = team.id
            k.default_visibility = "public"
            k.agent_key = "defaults-bot"
            session.add(k)
            session.commit()
            team_id = team.id

        # 1. No explicit team_id or is_public -> credential default_team_id applies (team forces non-public)
        r1 = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={
                "summary": "Default Team Entry",
                "content": "uses credential default team",
                "idempotency_key": "idem-origin-1",
            },
        )
        assert r1.status_code in (200, 201), r1.text
        e1_id = r1.json()["id"]
        with Session(app.state.engine) as session:
            e1 = session.get(Entry, e1_id)
            assert e1 is not None
            assert e1.team_id == team_id
            assert e1.is_public is False
            original_snapshot = dict(e1.created_by_snapshot or {})

        # Idempotency replay from a DIFFERENT credential (user_jwt) with matching effective visibility/payload must preserve first-write origin
        r1_replay = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={
                "summary": "Default Team Entry",
                "content": "uses credential default team",
                "team_id": "alpha",
                "is_public": False,
                "idempotency_key": "idem-origin-1",
            },
        )
        assert r1_replay.status_code in (200, 201), r1_replay.text
        assert r1_replay.json()["id"] == e1_id
        with Session(app.state.engine) as session:
            e1_after = session.get(Entry, e1_id)
            assert e1_after is not None
            assert e1_after.created_by_auth_type == "api_key"
            assert e1_after.created_by_credential_id == key_id
            assert e1_after.created_by_snapshot == original_snapshot

        # 2. Clear default_team_id; credential default_visibility='public' applies when is_public omitted
        with Session(app.state.engine) as session:
            k = session.get(ApiKey, key_id)
            assert k is not None
            k.default_team_id = None
            k.default_visibility = "public"
            session.add(k)
            session.commit()

        r2 = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={"summary": "Default Public", "content": "should be public"},
        )
        assert r2.status_code in (200, 201), r2.text
        with Session(app.state.engine) as session:
            e2 = session.get(Entry, r2.json()["id"])
            assert e2 is not None
            assert e2.team_id is None
            assert e2.is_public is True

        # 3. Explicit is_public=False overrides credential default_visibility='public'
        r3 = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {key_raw}"},
            json={
                "summary": "Explicit Private",
                "content": "explicit overrides default",
                "is_public": False,
            },
        )
        assert r3.status_code in (200, 201), r3.text
        with Session(app.state.engine) as session:
            e3 = session.get(Entry, r3.json()["id"])
            assert e3 is not None
            assert e3.is_public is False


def test_sanitize_mcp_tool_name_rejects_invalid_values():
    assert sanitize_mcp_tool_name("create_entry") == "create_entry"
    assert sanitize_mcp_tool_name("recteon.entries:create-v2") == "recteon.entries:create-v2"
    assert sanitize_mcp_tool_name("") is None
    assert sanitize_mcp_tool_name(None) is None
    assert sanitize_mcp_tool_name("bad tool name with spaces") is None
    assert sanitize_mcp_tool_name("../evil") is None
    assert sanitize_mcp_tool_name("a" * 129) is None
