"""TPV0107 P3 TDD tests — Grant Protocol, Scopes 9-State Matrix & Authz Doc (b2).

Covers BDD-4, BDD-5, BDD-11, BDD-12, BDD-29, BDD-31.
Uses importlib.util.find_spec for unimplemented modules so P3 produces pure
AssertionError red-light failures without collection or import errors.

[PROD_NOT_TOUCHED] — isolated tmp_path create_app instances only.
"""

from __future__ import annotations

import importlib
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlmodel import Session

from recteon.main import create_app
from recteon.models import ApiKey, EntryShare

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _find_spec_safe(module_path: str):
    parts = module_path.split(".")
    for idx in range(1, len(parts)):
        if importlib.util.find_spec(".".join(parts[:idx])) is None:
            return None
    return importlib.util.find_spec(module_path)


def _require_attr(module_path: str, attr: str):
    spec = _find_spec_safe(module_path)
    assert spec is not None, f"missing module: {module_path}"
    mod = importlib.import_module(module_path)
    assert hasattr(mod, attr), f"missing symbol: {module_path}.{attr}"
    return getattr(mod, attr)


def _create_isolated_app(tmp_path: Path):
    from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    config = RecteonConfig(
        storage=RecteonStorage(data_dir=data_dir, db_path=db_path),
        server=RecteonServer(rate_limit_enabled=False),
        auth=RecteonAuth(captcha_enabled=False),
    )
    return create_app(data_dir=data_dir, db_path=db_path, config=config)


# =====================================================================
# BDD-31 & Q4 B1: scopes 9-input normalization matrix + I2 default deny
# =====================================================================


def test_bdd_31_normalize_scopes_9_state_matrix():
    """BDD-31: 9-input normalize_scopes matrix separates legacy NULL from explicit empty & OAuth None."""
    normalize_scopes = _require_attr("recteon.security.credential_limit", "normalize_scopes")
    credential_limit = _require_attr("recteon.security.credential_limit", "credential_limit")
    all_scopes = _require_attr("recteon.security.credential_limit", "ALL_SCOPES")
    cred_cls = _require_attr("recteon.security.credential", "Credential")
    kind_enum = _require_attr("recteon.security.credential", "CredentialKind")

    assert all_scopes == frozenset({"read", "write", "share", "delete"})

    cases = [
        # (kind, scopes, expected_normalized, expected_action_results)
        (
            kind_enum.API_KEY,
            None,
            all_scopes,
            {"read": True, "download": True, "write": True, "share": True, "delete": True, "account": True, "forbidden": True},
        ),
        (
            kind_enum.API_KEY,
            "",
            frozenset(),
            {"read": False, "download": False, "write": False, "share": False, "delete": False, "account": True, "forbidden": False},
        ),
        (
            kind_enum.API_KEY,
            "read",
            frozenset({"read"}),
            {"read": True, "download": True, "write": False, "share": False, "delete": False, "account": True, "forbidden": False},
        ),
        (
            kind_enum.OAUTH_ACCESS_TOKEN,
            None,
            None,
            {"read": False, "download": False, "write": False, "share": False, "delete": False, "account": True, "forbidden": False},
        ),
        (
            kind_enum.OAUTH_ACCESS_TOKEN,
            frozenset(),
            frozenset(),
            {"read": False, "download": False, "write": False, "share": False, "delete": False, "account": True, "forbidden": False},
        ),
        (
            kind_enum.OAUTH_ACCESS_TOKEN,
            frozenset({"read"}),
            frozenset({"read"}),
            {"read": True, "download": True, "write": False, "share": False, "delete": False, "account": True, "forbidden": False},
        ),
        (
            kind_enum.OAUTH_ACCESS_TOKEN,
            all_scopes,
            all_scopes,
            {"read": True, "download": True, "write": True, "share": True, "delete": True, "account": True, "forbidden": False},
        ),
        (
            kind_enum.SESSION_JWT,
            None,
            all_scopes,
            {"read": True, "download": True, "write": True, "share": True, "delete": True, "account": True, "forbidden": True},
        ),
        (
            kind_enum.MASTER_KEY,
            None,
            all_scopes,
            {"read": True, "download": True, "write": True, "share": True, "delete": True, "account": True, "forbidden": True},
        ),
        (
            kind_enum.SHARE_TOKEN,
            None,
            frozenset({"read"}),
            {"read": True, "download": True, "write": False, "share": False, "delete": False, "account": True, "forbidden": False},
        ),
    ]

    for kind, raw_scopes, expected_norm, expected_actions in cases:
        cred = cred_cls(kind=kind, material="mat", scopes=raw_scopes)
        assert normalize_scopes(cred) == expected_norm, f"normalize mismatch for {kind} {raw_scopes!r}"
        for action, want in expected_actions.items():
            got = credential_limit(cred, action)
            assert got is want, f"{kind}({raw_scopes!r}) action={action}: expected {want}, got {got}"


# =====================================================================
# BDD-5: EntryShare GrantProtocol Adapter & Lifecycle
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_5_entry_share_adapter_grant_protocol_and_lifecycle(tmp_path):
    """BDD-5: EntryShare adapts to GrantProtocol with scopes={'read'} and unified GrantLifecycle."""
    adapter_cls = _require_attr("recteon.security.grant_model", "EntryShareAdapter")
    lifecycle_cls = _require_attr("recteon.security.grant_model", "GrantLifecycle")
    grant_state = _require_attr("recteon.security.grant_model", "GrantState")

    now = datetime.now(timezone.utc).replace(tzinfo=None)

    active_share = EntryShare(
        id=1,
        entry_id=42,
        token_hash="h1",
        token_prefix="12345678",
        expires_at=now + timedelta(days=1),
        max_views=5,
        view_count=1,
        created_by=7,
        revoked_at=None,
    )
    adapter = adapter_cls(active_share)
    assert adapter.scopes == frozenset({"read"})
    assert adapter.granter_id == 7
    assert adapter.resource_key == 42
    assert not adapter.is_expired()
    assert not adapter.is_exhausted()
    assert not adapter.is_revoked()
    assert lifecycle_cls.check(adapter) == grant_state.ACTIVE

    revoked_share = EntryShare(
        id=2,
        entry_id=42,
        token_hash="h2",
        token_prefix="22345678",
        created_by=7,
        revoked_at=now,
    )
    assert lifecycle_cls.check(adapter_cls(revoked_share)) == grant_state.REVOKED

    expired_share = EntryShare(
        id=3,
        entry_id=42,
        token_hash="h3",
        token_prefix="32345678",
        expires_at=now - timedelta(minutes=1),
        created_by=7,
    )
    assert lifecycle_cls.check(adapter_cls(expired_share)) == grant_state.EXPIRED

    exhausted_share = EntryShare(
        id=4,
        entry_id=42,
        token_hash="h4",
        token_prefix="42345678",
        max_views=2,
        view_count=2,
        created_by=7,
    )
    assert lifecycle_cls.check(adapter_cls(exhausted_share)) == grant_state.EXHAUSTED


# =====================================================================
# BDD-11 & BDD-12: API Key lifecycle + optional scopes + known boundary
# =====================================================================


@pytest.mark.asyncio
async def test_bdd_11_apikey_full_lifecycle_and_optional_scopes_column(tmp_path):
    """BDD-11: ApiKey supports create -> auth 200 -> list (no plaintext) -> revoke -> 401 + scopes col."""
    _require_attr("recteon.security.credential_limit", "normalize_scopes")

    assert hasattr(ApiKey, "scopes"), "ApiKey model must define optional scopes column"
    app = _create_isolated_app(tmp_path)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        reg = await ac.post(
            "/api/v1/auth/register",
            json={"username": "bdd11user", "password": "testpass123"},
        )
        assert reg.status_code == 201
        jwt_hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        created = await ac.post("/api/v1/apikeys", json={"name": "cli-key"}, headers=jwt_hdr)
        assert created.status_code == 201
        key_data = created.json()
        rc_live_key = key_data["key"]
        key_id = key_data["id"]

        with Session(app.state.engine) as session:
            db_key = session.get(ApiKey, key_id)
            assert db_key is not None and db_key.scopes is None

        me_ok = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rc_live_key}"})
        assert me_ok.status_code == 200

        listed = await ac.get("/api/v1/apikeys", headers=jwt_hdr)
        assert listed.status_code == 200
        items = listed.json()["items"]
        assert len(items) == 1
        assert rc_live_key not in str(items[0])

        revoked = await ac.delete(f"/api/v1/apikeys/{key_id}", headers=jwt_hdr)
        assert revoked.status_code == 200

        me_gone = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rc_live_key}"})
        assert me_gone.status_code == 401


@pytest.mark.asyncio
async def test_bdd_12_apikey_admin_full_privilege_boundary_and_doc(tmp_path):
    """BDD-12: Admin rc_live_ key (scopes=NULL) can call admin stats (accepted risk); bob rc_live_ cannot delete alice entry."""
    _require_attr("recteon.security.credential_limit", "credential_limit")
    doc_path = REPO_ROOT / "docs" / "architecture" / "authz-model.md"
    assert doc_path.is_file(), f"missing authz model doc: {doc_path}"
    doc_text = doc_path.read_text(encoding="utf-8")
    assert "rc_live_" in doc_text
    assert "ApiKey" in doc_text or "API Key" in doc_text

    app = _create_isolated_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_reg = await ac.post(
            "/api/v1/auth/register",
            json={"username": "bdd12admin", "password": "testpass123"},
        )
        assert admin_reg.status_code == 201
        admin_key_resp = await ac.post(
            "/api/v1/apikeys",
            json={"name": "admin-key"},
            headers={"Authorization": f"Bearer {admin_reg.json()['access_token']}"},
        )
        assert admin_key_resp.status_code == 201
        admin_pv = admin_key_resp.json()["key"]

        stats = await ac.get("/api/v1/admin/stats", headers={"Authorization": f"Bearer {admin_pv}"})
        assert stats.status_code == 200

        ac.cookies.clear()
        bob_reg = await ac.post(
            "/api/v1/auth/register",
            json={"username": "bdd12bob", "password": "testpass123"},
        )
        assert bob_reg.status_code == 201
        bob_key_resp = await ac.post(
            "/api/v1/apikeys",
            json={"name": "bob-key"},
            headers={"Authorization": f"Bearer {bob_reg.json()['access_token']}"},
        )
        bob_pv = bob_key_resp.json()["key"]

        alice_entry = await ac.post(
            "/api/v1/entries",
            json={"summary": "admin priv", "slug": "bdd12-priv", "is_public": False},
            headers={"Authorization": f"Bearer {admin_pv}"},
        )
        assert alice_entry.status_code == 201

        bob_del = await ac.delete(
            "/api/v1/entries/bdd12-priv",
            headers={"Authorization": f"Bearer {bob_pv}"},
        )
        assert bob_del.status_code == 404


# =====================================================================
# BDD-4 & BDD-29: docs/architecture/authz-model.md completeness
# =====================================================================


def test_bdd_4_authz_model_doc_six_entities_four_questions():
    """BDD-4: authz-model.md covers L1-L4 (L2!=L3) and 6 entities x 4 lifecycle questions."""
    doc_path = REPO_ROOT / "docs" / "architecture" / "authz-model.md"
    assert doc_path.is_file(), f"missing authz model doc: {doc_path}"
    text = doc_path.read_text(encoding="utf-8")

    for entity in ["User", "Credential", "Client", "Grant", "Scope", "Resource"]:
        assert entity in text, f"entity {entity} missing from authz-model.md"
    for layer_sym in ["classify", "credential_limit", "user_permission", "decide"]:
        assert layer_sym in text, f"layer verification symbol {layer_sym} missing"
    assert "is_admin + scope" not in text


def test_bdd_29_authz_model_doc_58_api_by_6_mcp_risk_table():
    """BDD-29: authz-model.md maps all 58 APIs and 6 MCP tools into the 4 coarse scopes."""
    doc_path = REPO_ROOT / "docs" / "architecture" / "authz-model.md"
    assert doc_path.is_file(), f"missing authz model doc: {doc_path}"
    text = doc_path.read_text(encoding="utf-8")

    for mcp_tool in [
        "create_entry",
        "publish_files",
        "get_entry",
        "list_entries",
        "delete_entry",
        "list_teams",
    ]:
        assert mcp_tool in text, f"MCP tool {mcp_tool} missing from authz-model.md"

    for api_path in [
        "/api/v1/entries",
        "/api/v1/entries/{slug}",
        "/api/v1/entries/{slug}/download",
        "/api/v1/entries/{slug}/raw",
        "/api/v1/entries/{slug}/shares",
        "/api/v1/teams/{slug}",
        "/api/v1/apikeys/{key_id}",
        "/api/v1/admin/stats",
        "/api/v1/stars",
    ]:
        assert api_path in text, f"API path {api_path} missing from authz-model.md"

    scope_set = _require_attr("recteon.security.credential_limit", "ALL_SCOPES")
    assert scope_set == frozenset({"read", "write", "share", "delete"})
