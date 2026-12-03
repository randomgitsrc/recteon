#!/usr/bin/env python3
"""TPV0107 BDD-21 — 撤销生效延迟测量脚本（隔离运行，绝不触碰生产数据）。

在隔离环境中顺序实测四类撤销机制的生效延迟与校验状态：
  1. API Key 撤销（DELETE /api/v1/apikeys/{key_id}）
  2. Share Token 撤销（POST /api/v1/entries/{slug}/shares/revoke）
  3. 用户禁用（POST /api/v1/admin/users/{user_id}/disable）
  4. OAuth Grant 撤销（DELETE /api/v1/auth/oauth/grants/{grant_id}）
     （以及 OAuth 启用时的 Client 删除测量；AS 尚未就绪时安全标记 skipped）

输出每类的三要素：
  - method: 测量方法与测量点定义
  - latency_ms / measured_value / values: 实测毫秒延迟与状态码转移
  - environment: 单实例/存储后端/隔离配置/版本信息

隔离约束：
  * --data-dir 严禁指向 ~/.recteon/
  * 强制设置 RECTEON_DEBUG_MODE=1、RECTEON_AUTH__CAPTCHA_ENABLED=0、
    RECTEON_SERVER__RATE_LIMIT_ENABLED=0
  * 绝不访问 :8080、绝不读写生产数据库

用法：
  backend/.venv/bin/python scripts/measure-revocation-latency.py --json
  backend/.venv/bin/python scripts/measure-revocation-latency.py --data-dir <dir> --json <out.json>
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"


def _find_spec_safe(module_path: str) -> Any:
    parts = module_path.split(".")
    for idx in range(1, len(parts)):
        if importlib.util.find_spec(".".join(parts[:idx])) is None:
            return None
    return importlib.util.find_spec(module_path)


def _oauth_ready() -> bool:
    if _find_spec_safe("recteon.oauth.server") is None:
        return False
    cfg_spec = _find_spec_safe("recteon.config")
    if cfg_spec is None:
        return False
    cfg_mod = importlib.import_module("recteon.config")
    return hasattr(cfg_mod, "RecteonOAuth")


def _validate_data_dir(raw_dir: str | None) -> tuple[Path, tempfile.TemporaryDirectory[str] | None]:
    prod_dir = (Path.home() / ".recteon").resolve()
    if raw_dir is None:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="recteon-revocation-latency-")
        data_dir = (Path(tmp_ctx.name) / "data").resolve()
        return data_dir, tmp_ctx

    candidate = Path(raw_dir).expanduser().resolve()
    if candidate == prod_dir or candidate.is_relative_to(prod_dir):
        raise ValueError(f"Refusing to run with --data-dir inside production directory: {candidate}")
    return candidate, None


def _round_ms(seconds: float) -> float:
    return round(seconds * 1000.0, 3)


def _authorize_and_mint(
    new_client: Any,
    *,
    user_jwt: str,
    admin_jwt: str,
    client_id: str,
    scope: str = "read",
) -> tuple[str, int]:
    client_resp = new_client().post(
        "/api/v1/admin/oauth/clients",
        json={
            "client_id": client_id,
            "client_name": f"Metrics {client_id}",
            "redirect_uris": ["http://127.0.0.1:8889/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
        },
        headers={"Authorization": f"Bearer {admin_jwt}"},
    )
    if client_resp.status_code not in (200, 201):
        raise RuntimeError(
            f"failed to create oauth client {client_id}: {client_resp.status_code} {client_resp.text}"
        )

    verifier = f"verifier-{client_id}-012345678901234567890123456789"
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    ctx_resp = new_client().get(
        "/api/v1/oauth/consent-context",
        params={
            "client_id": client_id,
            "redirect_uri": "http://127.0.0.1:8889/callback",
            "response_type": "code",
            "scope": scope,
            "state": f"st-{client_id}",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        headers={"Authorization": f"Bearer {user_jwt}"},
    )
    if ctx_resp.status_code != 200:
        raise RuntimeError(
            f"consent-context failed: {ctx_resp.status_code} {ctx_resp.text}"
        )
    csrf_tok = ctx_resp.json()["csrf_token"]

    consent_resp = new_client().post(
        "/api/v1/oauth/authorize/consent",
        json={"decision": "approve", "client_id": client_id, "state": f"st-{client_id}"},
        headers={
            "Authorization": f"Bearer {user_jwt}",
            "X-CSRF-Token": csrf_tok,
            # Must match the instance's configured server.base_url (consent origin
            # verification never trusts the request Host header).
            "Origin": "http://test",
        },
    )
    if consent_resp.status_code != 200:
        raise RuntimeError(
            f"consent approve failed: {consent_resp.status_code} {consent_resp.text}"
        )

    code = parse_qs(urlparse(consent_resp.json()["redirect_to"]).query)["code"][0]
    tok_resp = new_client().post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "http://127.0.0.1:8889/callback",
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    if tok_resp.status_code != 200:
        raise RuntimeError(f"/oauth/token failed: {tok_resp.status_code} {tok_resp.text}")

    grants_resp = new_client().get(
        "/api/v1/auth/oauth/grants",
        headers={"Authorization": f"Bearer {user_jwt}"},
    )
    if grants_resp.status_code != 200:
        raise RuntimeError(f"list grants failed: {grants_resp.status_code} {grants_resp.text}")

    matching = [g for g in grants_resp.json().get("items", []) if g.get("client_id") == client_id]
    if not matching:
        raise RuntimeError(f"no grant found for client_id={client_id}")
    return tok_resp.json()["access_token"], matching[0]["grant_id"]


def _measure_avg_verify_ms(new_client: Any, token: str, samples: int = 10) -> float:
    client = new_client()
    headers = {"Authorization": f"Bearer {token}"}
    t0 = time.perf_counter()
    for _ in range(samples):
        resp = client.get("/api/v1/auth/me", headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"verification baseline failed: {resp.status_code}")
    elapsed = time.perf_counter() - t0
    return _round_ms(elapsed / samples)


def run_measurements(data_dir: Path) -> dict[str, Any]:
    db_path = data_dir.parent / "recteon.db"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    if db_path.exists():
        db_path.unlink()
    data_dir.mkdir(parents=True, exist_ok=True)

    os.environ["RECTEON_DEBUG_MODE"] = "1"
    os.environ["RECTEON_STORAGE__DATA_DIR"] = str(data_dir)
    os.environ["RECTEON_STORAGE__DB_PATH"] = str(db_path)
    os.environ["RECTEON_AUTH__CAPTCHA_ENABLED"] = "0"
    os.environ["RECTEON_SERVER__RATE_LIMIT_ENABLED"] = "0"
    os.environ.pop("RECTEON_SERVER__API_KEY", None)
    os.environ.pop("RECTEON_AUTH__SECRET_KEY", None)

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from fastapi.testclient import TestClient

    from recteon import __version__
    from recteon.config import RecteonAuth, RecteonConfig, RecteonServer, RecteonStorage
    from recteon.main import create_app

    oauth_available = _oauth_ready()
    cfg_kwargs: dict[str, Any] = {
        "storage": RecteonStorage(data_dir=data_dir, db_path=db_path),
        # Consent-origin verification trusts deployment config only (never the
        # request Host header), so the isolated instance must declare its own base_url.
        "server": RecteonServer(rate_limit_enabled=False, base_url="http://test"),
        "auth": RecteonAuth(captcha_enabled=False, allow_registration=True),
        "debug_mode": True,
    }
    if oauth_available:
        cfg_mod = importlib.import_module("recteon.config")
        cfg_kwargs["oauth"] = cfg_mod.RecteonOAuth(enabled=True, allow_public_clients=True)

    config = RecteonConfig(**cfg_kwargs)
    app = create_app(data_dir=data_dir, db_path=db_path, config=config)

    def new_client() -> TestClient:
        return TestClient(app)

    def register(username: str, password: str = "testpass123") -> dict[str, Any]:
        resp = new_client().post(
            "/api/v1/auth/register",
            json={"username": username, "password": password},
        )
        if resp.status_code != 201:
            raise RuntimeError(f"register {username} failed: {resp.status_code} {resp.text}")
        return resp.json()

    env_info = {
        "instances": 1,
        "deployment_mode": "single-instance-in-process-asgi",
        "storage_backend": "sqlite-wal",
        "recteon_version": __version__,
        "oauth_available": oauth_available,
        "oauth_enabled": oauth_available,
        "data_dir": str(data_dir),
        "db_path": str(db_path),
        "debug_mode": True,
        "captcha_enabled": False,
        "rate_limit_enabled": False,
        "prod_touched": False,
    }

    admin_reg = register("rev-admin")
    admin_jwt = admin_reg["access_token"]
    worker_reg = register("rev-worker")
    worker_jwt = worker_reg["access_token"]
    target_reg = register("rev-disable-target")
    target_jwt = target_reg["access_token"]
    target_user_id = target_reg["user"]["id"]

    results: list[dict[str, Any]] = []

    # 1. API Key revocation
    k_resp = new_client().post(
        "/api/v1/apikeys",
        json={"name": "rev-latency-key"},
        headers={"Authorization": f"Bearer {worker_jwt}"},
    )
    if k_resp.status_code != 201:
        raise RuntimeError(f"create apikey failed: {k_resp.status_code} {k_resp.text}")
    rc_live_key = k_resp.json()["key"]
    key_id = k_resp.json()["id"]

    before_pv = new_client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rc_live_key}"})
    if before_pv.status_code != 200:
        raise RuntimeError(f"apikey pre-check failed: {before_pv.status_code}")

    t0 = time.perf_counter()
    del_pv = new_client().delete(
        f"/api/v1/apikeys/{key_id}",
        headers={"Authorization": f"Bearer {worker_jwt}"},
    )
    t1 = time.perf_counter()
    after_pv = new_client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rc_live_key}"})
    t2 = time.perf_counter()

    if del_pv.status_code != 200:
        raise RuntimeError(f"apikey revoke failed: {del_pv.status_code} {del_pv.text}")

    api_key_total_ms = _round_ms(t2 - t0)
    results.append(
        {
            "kind": "api_key_revoke",
            "status": "measured",
            "method": {
                "description": (
                    "Create rc_live_ API key, confirm 200 on GET /api/v1/auth/me, revoke via "
                    "DELETE /api/v1/apikeys/{key_id}, immediately verify rejection on GET /api/v1/auth/me."
                ),
                "revoke_endpoint": "DELETE /api/v1/apikeys/{key_id}",
                "verify_endpoint": "GET /api/v1/auth/me",
                "clock": "time.perf_counter",
                "measurement_points": "t0 before DELETE -> t1 after DELETE -> t2 after verification GET",
            },
            "latency_ms": api_key_total_ms,
            "measured_value": api_key_total_ms,
            "values": {
                "revoke_ms": _round_ms(t1 - t0),
                "verify_ms": _round_ms(t2 - t1),
                "total_ms": api_key_total_ms,
                "before_status": before_pv.status_code,
                "revoke_status": del_pv.status_code,
                "after_status": after_pv.status_code,
                "rejected_immediately": after_pv.status_code == 401,
            },
            "environment": dict(env_info),
        }
    )

    # 2. Share Token revocation
    share_slug = "rev-share-entry"
    ent_resp = new_client().post(
        "/api/v1/entries",
        json={"slug": share_slug, "summary": "revocation latency share host", "is_public": False},
        headers={"Authorization": f"Bearer {worker_jwt}"},
    )
    if ent_resp.status_code not in (200, 201):
        raise RuntimeError(f"create entry failed: {ent_resp.status_code} {ent_resp.text}")

    sh_create = new_client().post(
        f"/api/v1/entries/{share_slug}/shares",
        json={},
        headers={"Authorization": f"Bearer {worker_jwt}"},
    )
    if sh_create.status_code != 201:
        raise RuntimeError(f"create share failed: {sh_create.status_code} {sh_create.text}")
    sh_data = sh_create.json()
    match = re.search(r"[?&]share=([^&]+)", sh_data.get("share_url", ""))
    if not match:
        raise RuntimeError(f"share token missing from share_url: {sh_data}")
    share_token = match.group(1)
    share_id = sh_data["id"]

    before_sh = new_client().get(f"/api/v1/entries/{share_slug}?share={share_token}")
    if before_sh.status_code != 200:
        raise RuntimeError(f"share pre-check failed: {before_sh.status_code}")

    t0 = time.perf_counter()
    rev_sh = new_client().post(
        f"/api/v1/entries/{share_slug}/shares/revoke",
        json={"share_ids": [share_id]},
        headers={"Authorization": f"Bearer {worker_jwt}"},
    )
    t1 = time.perf_counter()
    after_sh = new_client().get(f"/api/v1/entries/{share_slug}?share={share_token}")
    t2 = time.perf_counter()

    if rev_sh.status_code != 200:
        raise RuntimeError(f"share revoke failed: {rev_sh.status_code} {rev_sh.text}")

    share_total_ms = _round_ms(t2 - t0)
    results.append(
        {
            "kind": "share_revoke",
            "status": "measured",
            "method": {
                "description": (
                    "Create private entry + share link, confirm 200 via ?share=<token>, revoke via "
                    "POST /api/v1/entries/{slug}/shares/revoke, immediately verify rejection."
                ),
                "revoke_endpoint": "POST /api/v1/entries/{slug}/shares/revoke",
                "verify_endpoint": "GET /api/v1/entries/{slug}?share=<token>",
                "clock": "time.perf_counter",
                "measurement_points": "t0 before POST revoke -> t1 after POST revoke -> t2 after verification GET",
            },
            "latency_ms": share_total_ms,
            "measured_value": share_total_ms,
            "values": {
                "revoke_ms": _round_ms(t1 - t0),
                "verify_ms": _round_ms(t2 - t1),
                "total_ms": share_total_ms,
                "before_status": before_sh.status_code,
                "revoke_status": rev_sh.status_code,
                "after_status": after_sh.status_code,
                "rejected_immediately": after_sh.status_code in (401, 403, 404),
            },
            "environment": dict(env_info),
        }
    )

    # Baseline verification timings while worker credentials are active
    baseline_jwt_ms = _measure_avg_verify_ms(new_client, worker_jwt)
    k_base = new_client().post(
        "/api/v1/apikeys",
        json={"name": "rev-baseline-key"},
        headers={"Authorization": f"Bearer {worker_jwt}"},
    )
    if k_base.status_code != 201:
        raise RuntimeError(f"baseline apikey failed: {k_base.status_code}")
    baseline_rc_live_ms = _measure_avg_verify_ms(new_client, k_base.json()["key"])
    baseline_oauth_ms: float | None = None

    # 3. OAuth Grant revocation (and Client disable when OAuth AS is available)
    if oauth_available:
        at_grant, grant_id = _authorize_and_mint(
            new_client,
            user_jwt=worker_jwt,
            admin_jwt=admin_jwt,
            client_id="mcp-rev-grant",
            scope="read",
        )
        baseline_oauth_ms = _measure_avg_verify_ms(new_client, at_grant)

        before_g = new_client().get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {at_grant}"},
        )
        if before_g.status_code != 200:
            raise RuntimeError(f"oauth grant pre-check failed: {before_g.status_code}")

        t0 = time.perf_counter()
        del_g = new_client().delete(
            f"/api/v1/auth/oauth/grants/{grant_id}",
            headers={"Authorization": f"Bearer {worker_jwt}"},
        )
        t1 = time.perf_counter()
        after_g = new_client().get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {at_grant}"},
        )
        t2 = time.perf_counter()

        if del_g.status_code not in (200, 204):
            raise RuntimeError(f"oauth grant revoke failed: {del_g.status_code} {del_g.text}")

        oauth_grant_total_ms = _round_ms(t2 - t0)
        results.append(
            {
                "kind": "oauth_grant_revoke",
                "status": "measured",
                "method": {
                    "description": (
                        "Authorize PKCE OAuth grant and exchange access token, confirm 200 on "
                        "GET /api/v1/auth/me, revoke via DELETE /api/v1/auth/oauth/grants/{grant_id}, "
                        "immediately verify rejection on GET /api/v1/auth/me."
                    ),
                    "revoke_endpoint": "DELETE /api/v1/auth/oauth/grants/{grant_id}",
                    "verify_endpoint": "GET /api/v1/auth/me",
                    "clock": "time.perf_counter",
                    "measurement_points": "t0 before DELETE grant -> t1 after DELETE grant -> t2 after verification GET",
                },
                "latency_ms": oauth_grant_total_ms,
                "measured_value": oauth_grant_total_ms,
                "values": {
                    "revoke_ms": _round_ms(t1 - t0),
                    "verify_ms": _round_ms(t2 - t1),
                    "total_ms": oauth_grant_total_ms,
                    "before_status": before_g.status_code,
                    "revoke_status": del_g.status_code,
                    "after_status": after_g.status_code,
                    "rejected_immediately": after_g.status_code in (401, 403),
                },
                "environment": dict(env_info),
            }
        )

        at_client, _ = _authorize_and_mint(
            new_client,
            user_jwt=worker_jwt,
            admin_jwt=admin_jwt,
            client_id="mcp-rev-client",
            scope="read",
        )
        before_c = new_client().get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {at_client}"},
        )
        if before_c.status_code != 200:
            raise RuntimeError(f"oauth client pre-check failed: {before_c.status_code}")

        t0 = time.perf_counter()
        del_c = new_client().delete(
            "/api/v1/admin/oauth/clients/mcp-rev-client",
            headers={"Authorization": f"Bearer {admin_jwt}"},
        )
        t1 = time.perf_counter()
        after_c = new_client().get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {at_client}"},
        )
        t2 = time.perf_counter()

        if del_c.status_code not in (200, 204):
            raise RuntimeError(f"oauth client delete failed: {del_c.status_code} {del_c.text}")

        oauth_client_total_ms = _round_ms(t2 - t0)
        results.append(
            {
                "kind": "oauth_client_disable",
                "status": "measured",
                "method": {
                    "description": (
                        "Mint OAuth access token for client, delete client via "
                        "DELETE /api/v1/admin/oauth/clients/{client_id}, immediately verify rejection."
                    ),
                    "revoke_endpoint": "DELETE /api/v1/admin/oauth/clients/{client_id}",
                    "verify_endpoint": "GET /api/v1/auth/me",
                    "clock": "time.perf_counter",
                    "measurement_points": "t0 before DELETE client -> t1 after DELETE client -> t2 after verification GET",
                },
                "latency_ms": oauth_client_total_ms,
                "measured_value": oauth_client_total_ms,
                "values": {
                    "revoke_ms": _round_ms(t1 - t0),
                    "verify_ms": _round_ms(t2 - t1),
                    "total_ms": oauth_client_total_ms,
                    "before_status": before_c.status_code,
                    "revoke_status": del_c.status_code,
                    "after_status": after_c.status_code,
                    "rejected_immediately": after_c.status_code in (401, 403),
                },
                "environment": dict(env_info),
            }
        )
    else:
        results.append(
            {
                "kind": "oauth_grant_revoke",
                "status": "skipped",
                "skip_reason": "OAuth AS modules (recteon.oauth.server / RecteonOAuth) not yet implemented",
                "method": {
                    "description": (
                        "Planned: authorize PKCE OAuth grant, revoke via "
                        "DELETE /api/v1/auth/oauth/grants/{grant_id}, immediately verify rejection on GET /api/v1/auth/me."
                    ),
                    "revoke_endpoint": "DELETE /api/v1/auth/oauth/grants/{grant_id}",
                    "verify_endpoint": "GET /api/v1/auth/me",
                    "clock": "time.perf_counter",
                    "measurement_points": "t0 before DELETE grant -> t1 after DELETE grant -> t2 after verification GET",
                },
                "latency_ms": None,
                "measured_value": None,
                "values": {
                    "revoke_ms": None,
                    "verify_ms": None,
                    "total_ms": None,
                    "before_status": None,
                    "revoke_status": None,
                    "after_status": None,
                    "rejected_immediately": None,
                },
                "environment": dict(env_info),
            }
        )

    # 4. User disable (tests session JWT + API key, plus OAuth AT if OAuth is ready)
    tk_resp = new_client().post(
        "/api/v1/apikeys",
        json={"name": "rev-target-key"},
        headers={"Authorization": f"Bearer {target_jwt}"},
    )
    if tk_resp.status_code != 201:
        raise RuntimeError(f"target apikey failed: {tk_resp.status_code} {tk_resp.text}")
    target_pv = tk_resp.json()["key"]

    target_oauth_at: str | None = None
    if oauth_available:
        target_oauth_at, _ = _authorize_and_mint(
            new_client,
            user_jwt=target_jwt,
            admin_jwt=admin_jwt,
            client_id="mcp-rev-user",
            scope="read",
        )

    before_jwt = new_client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {target_jwt}"})
    before_t_pv = new_client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {target_pv}"})
    if before_jwt.status_code != 200 or before_t_pv.status_code != 200:
        raise RuntimeError("user_disable pre-check failed")

    t0 = time.perf_counter()
    dis_resp = new_client().post(
        f"/api/v1/admin/users/{target_user_id}/disable",
        headers={"Authorization": f"Bearer {admin_jwt}"},
    )
    t1 = time.perf_counter()
    after_jwt = new_client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {target_jwt}"})
    t2 = time.perf_counter()
    after_t_pv = new_client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {target_pv}"})
    t3 = time.perf_counter()

    after_t_oauth_status: int | None = None
    verify_oauth_ms: float | None = None
    if target_oauth_at is not None:
        t_o0 = time.perf_counter()
        after_t_oauth = new_client().get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {target_oauth_at}"},
        )
        verify_oauth_ms = _round_ms(time.perf_counter() - t_o0)
        after_t_oauth_status = after_t_oauth.status_code

    if dis_resp.status_code != 200:
        raise RuntimeError(f"user disable failed: {dis_resp.status_code} {dis_resp.text}")

    user_total_ms = _round_ms(t3 - t0)
    rejected_all = (after_jwt.status_code == 401) and (after_t_pv.status_code == 401)
    if after_t_oauth_status is not None:
        rejected_all = rejected_all and (after_t_oauth_status in (401, 403))

    results.append(
        {
            "kind": "user_disable",
            "status": "measured",
            "method": {
                "description": (
                    "Create target user with active JWT + rc_live_ API key (+ OAuth AT when enabled), "
                    "disable via POST /api/v1/admin/users/{user_id}/disable, immediately verify "
                    "rejection across all active credentials on GET /api/v1/auth/me."
                ),
                "revoke_endpoint": "POST /api/v1/admin/users/{user_id}/disable",
                "verify_endpoint": "GET /api/v1/auth/me",
                "clock": "time.perf_counter",
                "measurement_points": "t0 before POST disable -> t1 after disable -> t2 after JWT verify -> t3 after API key verify",
            },
            "latency_ms": user_total_ms,
            "measured_value": user_total_ms,
            "values": {
                "revoke_ms": _round_ms(t1 - t0),
                "verify_jwt_ms": _round_ms(t2 - t1),
                "verify_apikey_ms": _round_ms(t3 - t2),
                "verify_oauth_ms": verify_oauth_ms,
                "total_ms": user_total_ms,
                "before_jwt_status": before_jwt.status_code,
                "before_apikey_status": before_t_pv.status_code,
                "disable_status": dis_resp.status_code,
                "after_jwt_status": after_jwt.status_code,
                "after_apikey_status": after_t_pv.status_code,
                "after_oauth_status": after_t_oauth_status,
                "rejected_immediately": rejected_all,
            },
            "environment": dict(env_info),
        }
    )

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "recteon_version": __version__,
        "isolation": {
            "data_dir": str(data_dir),
            "db_path": str(db_path),
            "debug_mode": True,
            "captcha_enabled": False,
            "rate_limit_enabled": False,
            "prod_touched": False,
        },
        "environment": env_info,
        "results": results,
        "token_verification_latency_ms": {
            "samples": 10,
            "session_jwt_avg_ms": baseline_jwt_ms,
            "api_key_avg_ms": baseline_rc_live_ms,
            "oauth_access_token_avg_ms": baseline_oauth_ms,
        },
    }


def _print_summary(report: dict[str, Any]) -> None:
    env = report["environment"]
    print("=" * 72)
    print("TPV0107 BDD-21 Revocation Latency Report")
    print("=" * 72)
    print(
        f"Environment: instances={env['instances']} backend={env['storage_backend']} "
        f"version={env['recteon_version']} oauth_enabled={env['oauth_enabled']} "
        f"prod_touched={env['prod_touched']}"
    )
    print(f"Data dir: {env['data_dir']}")
    print("\n[Revocation Metrics]")
    for item in report["results"]:
        val = item["latency_ms"]
        val_str = f"{val:.3f} ms" if isinstance(val, (int, float)) else str(item.get("skip_reason", "skipped"))
        print(f"  - {item['kind']:20s} [{item['status']:8s}] {val_str}")
    ver = report["token_verification_latency_ms"]
    print(
        f"\n[Token Verification Avg ({ver['samples']} reqs)] "
        f"jwt={ver['session_jwt_avg_ms']} ms | rc_live_={ver['api_key_avg_ms']} ms | "
        f"oauth={ver['oauth_access_token_avg_ms']}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Measure Recteon revocation latency in an isolated environment (BDD-21)."
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Isolated data directory (must NOT point inside ~/.recteon/)",
    )
    parser.add_argument(
        "--json",
        nargs="?",
        const="-",
        default=None,
        help="Output JSON to stdout (no value) or write JSON report to the given path",
    )
    args = parser.parse_args()

    try:
        data_dir, tmp_ctx = _validate_data_dir(args.data_dir)
    except ValueError as exc:
        sys.stderr.write(f"Isolation check failed: {exc}\n")
        return 1

    try:
        report = run_measurements(data_dir)
        payload = json.dumps(report, indent=2, ensure_ascii=False)
        if args.json == "-":
            print(payload)
        elif args.json is not None:
            out_path = Path(args.json).expanduser().resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as fh:
                fh.write(payload)
            _print_summary(report)
            print(f"\nJSON report written to: {out_path}")
        else:
            _print_summary(report)
        return 0
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    sys.exit(main())
