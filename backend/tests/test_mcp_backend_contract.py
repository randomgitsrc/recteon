"""Backend-to-MCP API contract tests.

Verifies real FastAPI response payloads against the field names and value types
consumed by packages/mcp-server so mock drift cannot hide schema mismatches
(such as EntryListItem.file_count vs files, CreateEntryResponse.origin/teams,
and numeric team_id).
"""

from __future__ import annotations

from httpx import AsyncClient


async def _register_and_create_key(
    client: AsyncClient, username: str = "contract_user"
) -> tuple[str, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Password123!"},
    )
    assert reg.status_code in (200, 201), reg.text
    jwt_token = reg.json()["access_token"]
    jwt_headers = {"Authorization": f"Bearer {jwt_token}"}

    team_res = await client.post("/api/v1/teams", json={"name": "Contract Lab"}, headers=jwt_headers)
    assert team_res.status_code in (200, 201), team_res.text
    team_slug = team_res.json()["slug"]

    key_res = await client.post(
        "/api/v1/apikeys",
        json={
            "name": "mcp-contract-key",
            "display_label": "Contract Bot",
            "agent_key": "contract-bot",
            "client_type": "codex",
            "default_visibility": "team",
            "default_team_id": team_slug,
        },
        headers=jwt_headers,
    )
    assert key_res.status_code in (200, 201), key_res.text
    return key_res.json()["key"], team_slug


async def test_mcp_backend_contract_create_list_idempotency_and_me(client: AsyncClient):
    api_key, team_slug = await _register_and_create_key(client)
    headers = {"Authorization": f"Bearer {api_key}", "X-Recteon-Source": "mcp"}

    # 1. GET /api/v1/auth/me exposes credential with default_team_slug
    me_res = await client.get("/api/v1/auth/me", headers=headers)
    assert me_res.status_code == 200, me_res.text
    me_body = me_res.json()
    assert isinstance(me_body["credential"]["default_team_id"], int)
    assert me_body["credential"]["default_team_slug"] == team_slug
    assert me_body["credential"]["agent_key"] == "contract-bot"

    # 2. POST /api/v1/entries returns origin, numeric team_id, team, and teams
    idem_key = "contract-idem-001"
    payload = {
        "summary": "Contract Multi-File Entry",
        "tags": ["contract"],
        "team_ids": [team_slug],
        "idempotency_key": idem_key,
        "client_ref": "run-contract-1",
        "files": [
            {"filename": "README.md", "content": "# Contract"},
            {"filename": "a.txt", "content": "alpha"},
            {"filename": "b.txt", "content": "beta"},
        ],
    }
    create_res = await client.post("/api/v1/entries", json=payload, headers=headers)
    assert create_res.status_code == 201, create_res.text
    created = create_res.json()

    assert isinstance(created["team_id"], int)
    assert created["team"] == {"slug": team_slug, "name": "Contract Lab"}
    assert created["teams"] == [{"slug": team_slug, "name": "Contract Lab"}]
    assert created["origin"] is not None
    assert created["origin"]["created_by"]["agent_key"] == "contract-bot"
    assert created["origin"]["created_by"]["display_label"] == "Contract Bot"
    assert created["origin"]["declared_context"]["client_ref"] == "run-contract-1"
    assert len(created["files"]) == 3

    # 3. Idempotent replay returns identical team_id, team, teams, and origin
    replay_res = await client.post("/api/v1/entries", json=payload, headers=headers)
    assert replay_res.status_code == 200, replay_res.text
    replayed = replay_res.json()
    assert replayed["slug"] == created["slug"]
    assert replayed["team_id"] == created["team_id"]
    assert replayed["team"] == created["team"]
    assert replayed["teams"] == created["teams"]
    assert replayed["origin"] == created["origin"]

    # 4. GET /api/v1/entries returns EntryListItem with file_count (int) and NO files array
    list_res = await client.get("/api/v1/entries", headers=headers)
    assert list_res.status_code == 200, list_res.text
    list_body = list_res.json()
    matched = [item for item in list_body["items"] if item["slug"] == created["slug"]]
    assert len(matched) == 1
    item = matched[0]
    assert "files" not in item
    assert item["file_count"] == 3
    assert isinstance(item["team_id"], int)
    assert item["team"] == {"slug": team_slug, "name": "Contract Lab"}
    assert item["teams"] == [{"slug": team_slug, "name": "Contract Lab"}]
    assert item["origin"]["agent_key"] == "contract-bot"

    # 5. GET /api/v1/entries/audit-events returns numeric team_id
    audit_res = await client.get(
        f"/api/v1/entries/audit-events?entry_slug={created['slug']}",
        headers=headers,
    )
    assert audit_res.status_code == 200, audit_res.text
    events = audit_res.json()["items"]
    assert len(events) >= 1
    assert isinstance(events[0]["team_id"], int)
