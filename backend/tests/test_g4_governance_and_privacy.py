"""Tests for G4 T005: credential governance APIs, delete_policy own_only/disabled, activity stats, and public privacy boundary."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session, select

from recteon.config import RecteonAuth, RecteonConfig, RecteonOAuth, RecteonServer, RecteonStorage
from recteon.main import create_app
from recteon.models import Entry, EntryAuditEvent, Team, TeamMember


def _make_pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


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
        ),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


async def _register(ac: AsyncClient, username: str, password: str = "password123") -> tuple[str, int]:
    r = await ac.post("/api/v1/auth/register", json={"username": username, "password": password})
    assert r.status_code in (200, 201), r.text
    return r.json()["access_token"], r.json()["user"]["id"]


async def _issue_oauth_with_governance(
    ac: AsyncClient,
    user_jwt: str,
    *,
    issuer: str = "https://hub.recteon.com",
    client_name: str = "Gemini App",
    governance: dict | None = None,
) -> tuple[str, int]:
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

    verifier = "verifier-" + "g" * 40
    challenge = _make_pkce_challenge(verifier)
    headers = {"Authorization": f"Bearer {user_jwt}", "Origin": issuer}

    ctx = await ac.get(
        "/api/v1/oauth/consent-context",
        headers=headers,
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "read write",
            "state": "gov-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    assert ctx.status_code == 200, ctx.text
    csrf = ctx.json()["csrf_token"]

    body = {"decision": "approve", "client_id": client_id, "state": "gov-state"}
    if governance:
        body.update(governance)
    consent = await ac.post(
        "/api/v1/oauth/authorize/consent",
        headers={**headers, "X-CSRF-Token": csrf},
        json=body,
    )
    assert consent.status_code == 200, consent.text
    grant_id = consent.json()["grant_id"]
    code = parse_qs(urlparse(consent.json()["redirect_to"]).query)["code"][0]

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
    return tok.json()["access_token"], grant_id


@pytest.mark.asyncio
async def test_credential_governance_crud_uniqueness_and_me_introspection(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_jwt, user_id = await _register(ac, "alice")
        with Session(app.state.engine) as session:
            team = Team(name="Core", slug="core", owner_id=user_id)
            session.add(team)
            session.flush()
            session.add(TeamMember(team_id=team.id, user_id=user_id, role="owner"))
            session.commit()
            team_id = team.id

        # Create OAuth grant with governance fields at consent time
        oauth_tok, grant_id = await _issue_oauth_with_governance(
            ac,
            user_jwt,
            governance={
                "display_label": "Gemini A",
                "agent_key": "gemini-a",
                "client_type": "gemini",
                "notes": "Research agent",
                "default_team_id": team_id,
                "default_visibility": "team",
                "delete_policy": "own_only",
            },
        )

        # GET /api/v1/auth/oauth/grants exposes governance + stats
        grants = await ac.get(
            "/api/v1/auth/oauth/grants",
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert grants.status_code == 200, grants.text
        g_item = grants.json()["items"][0]
        assert g_item["grant_id"] == grant_id
        assert g_item["display_label"] == "Gemini A"
        assert g_item["agent_key"] == "gemini-a"
        assert g_item["client_type"] == "gemini"
        assert g_item["default_team_id"] == team_id
        assert g_item["default_visibility"] == "team"
        assert g_item["delete_policy"] == "own_only"
        assert "created_7d" in g_item["stats"]
        assert "created_30d" in g_item["stats"]
        assert "deleted_30d" in g_item["stats"]

        # Cross-table agent_key collision on API key creation -> 409
        dup_key = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"name": "dup", "agent_key": "gemini-a"},
        )
        assert dup_key.status_code == 409, dup_key.text

        # Invalid agent_key format -> 422
        bad_key = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"name": "bad", "agent_key": "Bad Key!"},
        )
        assert bad_key.status_code == 422, bad_key.text

        # Valid API key creation with governance fields
        ok_key = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={
                "name": "opencode",
                "display_label": "OpenCode CLI",
                "agent_key": "opencode-main",
                "client_type": "opencode",
                "default_visibility": "private",
                "delete_policy": "own_only",
            },
        )
        assert ok_key.status_code == 201, ok_key.text
        key_id = ok_key.json()["id"]
        key_raw = ok_key.json()["key"]

        # PATCH API key governance metadata
        patched_key = await ac.patch(
            f"/api/v1/apikeys/{key_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"display_label": "OpenCode Pro", "delete_policy": "disabled"},
        )
        assert patched_key.status_code == 200, patched_key.text
        assert patched_key.json()["display_label"] == "OpenCode Pro"
        assert patched_key.json()["delete_policy"] == "disabled"

        # PATCH OAuth grant governance metadata
        patched_grant = await ac.patch(
            f"/api/v1/auth/oauth/grants/{grant_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"display_label": "Gemini Alpha", "notes": "Updated note"},
        )
        assert patched_grant.status_code == 200, patched_grant.text
        assert patched_grant.json()["display_label"] == "Gemini Alpha"
        assert patched_grant.json()["notes"] == "Updated note"

        # PATCH OAuth grant to colliding API key agent_key -> 409
        grant_collision = await ac.patch(
            f"/api/v1/auth/oauth/grants/{grant_id}",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"agent_key": "opencode-main"},
        )
        assert grant_collision.status_code == 409, grant_collision.text

        # GET /api/v1/auth/me returns credential introspection for API key & OAuth, omitted for session JWT
        me_session = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {user_jwt}"})
        assert me_session.status_code == 200
        assert "credential" not in me_session.json()

        me_key = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {key_raw}"})
        assert me_key.status_code == 200
        cred_k = me_key.json()["credential"]
        assert cred_k["id"] == key_id
        assert cred_k["auth_type"] == "api_key"
        assert cred_k["agent_key"] == "opencode-main"
        assert cred_k["display_label"] == "OpenCode Pro"
        assert cred_k["default_visibility"] == "private"
        assert cred_k["delete_policy"] == "disabled"

        # Exchange OAuth token -> /api/v1/auth/me introspection works with exchanged token too
        ex = await ac.post(
            "/api/v1/auth/oauth/exchange",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={"subject_token": oauth_tok},
        )
        assert ex.status_code == 200, ex.text
        me_oauth = await ac.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {ex.json()['access_token']}"},
        )
        assert me_oauth.status_code == 200
        cred_o = me_oauth.json()["credential"]
        assert cred_o["id"] == grant_id
        assert cred_o["auth_type"] == "oauth"
        assert cred_o["agent_key"] == "gemini-a"
        assert cred_o["display_label"] == "Gemini Alpha"
        assert cred_o["default_team_id"] == team_id
        assert cred_o["default_visibility"] == "team"
        assert cred_o["delete_policy"] == "own_only"


@pytest.mark.asyncio
async def test_delete_policy_own_only_disabled_and_public_privacy_boundary(tmp_path: Path):
    issuer = "https://hub.recteon.com"
    app = _create_app(tmp_path, issuer_url=issuer)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as ac:
        user_jwt, user_id = await _register(ac, "alice")

        # Key A: own_only
        ka = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={
                "name": "key-a",
                "agent_key": "agent-a",
                "display_label": "Agent A Secret Label",
                "client_type": "opencode",
                "delete_policy": "own_only",
            },
        )
        assert ka.status_code == 201
        ka_id, ka_raw = ka.json()["id"], ka.json()["key"]

        # Key B: disabled
        kb = await ac.post(
            "/api/v1/apikeys",
            headers={"Authorization": f"Bearer {user_jwt}"},
            json={
                "name": "key-b",
                "agent_key": "agent-b",
                "display_label": "Agent B Secret Label",
                "client_type": "hermes",
                "delete_policy": "disabled",
            },
        )
        assert kb.status_code == 201
        _kb_id, kb_raw = kb.json()["id"], kb.json()["key"]

        # Create public entry with Key A and another with Key B
        ea = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {ka_raw}", "X-Recteon-MCP-Tool": "create_entry"},
            json={
                "summary": "Public From A",
                "content": "hello from a",
                "is_public": True,
                "client_ref": "secret-session-ref-999",
            },
        )
        assert ea.status_code == 201
        slug_a, _id_a = ea.json()["slug"], ea.json()["id"]

        eb = await ac.post(
            "/api/v1/entries",
            headers={"Authorization": f"Bearer {kb_raw}", "X-Recteon-MCP-Tool": "create_entry"},
            json={"summary": "Public From B", "content": "hello from b", "is_public": True},
        )
        assert eb.status_code == 201
        slug_b = eb.json()["slug"]

        # Create legacy null-origin entry directly in DB
        with Session(app.state.engine) as session:
            legacy = Entry(
                slug="legacy-null-origin",
                summary="Legacy",
                owner_id=user_id,
                is_public=True,
                created_by_auth_type=None,
                created_by_credential_id=None,
                created_by_snapshot=None,
            )
            session.add(legacy)
            session.commit()

        # Key A (own_only) cannot delete Key B's entry -> 403 exact reason
        deny_b = await ac.delete(f"/api/v1/entries/{slug_b}", headers={"Authorization": f"Bearer {ka_raw}"})
        assert deny_b.status_code == 403, deny_b.text
        assert "Credential may only delete entries it created" in deny_b.text

        # Key A (own_only) cannot delete legacy null-origin entry -> 403 exact reason
        deny_legacy = await ac.delete(
            "/api/v1/entries/legacy-null-origin",
            headers={"Authorization": f"Bearer {ka_raw}"},
        )
        assert deny_legacy.status_code == 403, deny_legacy.text
        assert "Credential may only delete entries it created" in deny_legacy.text

        # Key B (disabled) cannot delete its OWN entry -> 403 clear reason
        deny_disabled = await ac.delete(
            f"/api/v1/entries/{slug_b}",
            headers={"Authorization": f"Bearer {kb_raw}"},
        )
        assert deny_disabled.status_code == 403, deny_disabled.text
        assert "Credential delete policy disables deletion" in deny_disabled.text

        # Verify permission_denied audit events were recorded
        with Session(app.state.engine) as session:
            denied_events = session.exec(
                select(EntryAuditEvent).where(EntryAuditEvent.action == "permission_denied")
            ).all()
            assert len(denied_events) >= 3

        # Authenticated list origin filter returns only Key A's entry with origin summary
        lst_auth = await ac.get(
            "/api/v1/entries",
            params={"created_by_agent": "agent-a", "client_type": "opencode", "auth_type": "api_key"},
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert lst_auth.status_code == 200
        assert [i["slug"] for i in lst_auth.json()["items"]] == [slug_a]
        assert lst_auth.json()["items"][0]["origin"]["agent_key"] == "agent-a"

        # Authenticated detail with include_audit=true returns origin + audit_events
        det_auth = await ac.get(
            f"/api/v1/entries/{slug_a}",
            params={"include_audit": "true"},
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert det_auth.status_code == 200
        det_json = det_auth.json()
        assert det_json["origin"]["created_by"]["agent_key"] == "agent-a"
        assert det_json["origin"]["declared_context"]["client_ref"] == "secret-session-ref-999"
        assert any(ev["action"] == "create" for ev in det_json["audit_events"])

        # Audit events list endpoint scoped to user
        audit_resp = await ac.get(
            "/api/v1/entries/audit-events",
            params={"entry_slug": slug_b, "action": "permission_denied", "limit": 10, "offset": 0},
            headers={"Authorization": f"Bearer {user_jwt}"},
        )
        assert audit_resp.status_code == 200
        assert audit_resp.json()["total"] >= 2

        # STRICT PUBLIC PRIVACY BOUNDARY: anonymous access (fresh client, no cookies)
        # MUST NOT leak any origin/audit fields
        async with AsyncClient(transport=ASGITransport(app=app), base_url=issuer) as anon_ac:
            det_anon = await anon_ac.get(
                f"/api/v1/entries/{slug_a}",
                params={"include_audit": "true"},
            )
            assert det_anon.status_code == 200
            anon_text = det_anon.text
            anon_json = det_anon.json()
            assert "origin" not in anon_json
            assert "audit_events" not in anon_json
            assert "created_by_snapshot" not in anon_json
            assert "updated_by_snapshot" not in anon_json
            assert "declared_context" not in anon_json
            for forbidden in ("agent-a", "Agent A Secret Label", "secret-session-ref-999", "credential_id"):
                assert forbidden not in anon_text

            lst_anon = await anon_ac.get("/api/v1/entries")
            assert lst_anon.status_code == 200
            for item in lst_anon.json()["items"]:
                assert "origin" not in item
            assert "agent-a" not in lst_anon.text

            # Anonymous probing with origin filters returns empty list
            probe_anon = await anon_ac.get("/api/v1/entries", params={"created_by_agent": "agent-a"})
            assert probe_anon.status_code == 200
            assert probe_anon.json()["items"] == []

        # Key A (own_only) CAN delete its OWN entry
        ok_del_a = await ac.delete(f"/api/v1/entries/{slug_a}", headers={"Authorization": f"Bearer {ka_raw}"})
        assert ok_del_a.status_code == 200

        # Activity stats on GET /api/v1/apikeys reflect Key A's 1 create & 1 delete
        keys_after = await ac.get("/api/v1/apikeys", headers={"Authorization": f"Bearer {user_jwt}"})
        assert keys_after.status_code == 200
        ka_after = next(k for k in keys_after.json()["items"] if k["id"] == ka_id)
        assert ka_after["stats"]["created_7d"] == 1
        assert ka_after["stats"]["created_30d"] == 1
        assert ka_after["stats"]["deleted_30d"] == 1
