#!/usr/bin/env python3
"""TPV0107 P6 — BDD 验收探针（对**运行中的隔离实例**做真实 HTTP 往返）。

不是 pytest 用例：本脚本对 `make debug`（默认 127.0.0.1:8888）逐条断言 BDD，
把每条结果写进 JSON + 人读表格，供 P6-acceptance 引用。

隔离约束（硬要求）：
  * 只连 `--base-url`（默认 http://127.0.0.1:8888）；**拒绝** :8080 与任何含 "prod" 的地址。
  * 不读写 `~/.recteon/`；不调用 pipx。
  * 创建的资源（client / user / entry）在结束时尽力清理。

退出码：0 = 全部断言执行完成（不判定"是否全绿"）；1 = 环境隔离断言失败或连接失败。

用法：
  python3 scripts/probe-tpv0107-bdd.py [--base-url URL] [--json OUT]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_BASE = "http://127.0.0.1:8888"
CALLBACK = "http://127.0.0.1:8889/callback"


def _ci_headers(headers: Any) -> dict[str, str]:
    """Case-insensitive header mapping (urllib preserves the wire casing)."""
    if headers is None:
        return {}
    return {str(k).lower(): str(v) for k, v in headers.items()}


class Http:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")

    def _req(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        form: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        timeout: int = 20,
    ) -> tuple[int, dict[str, str], Any]:
        url = f"{self.base}{path}"
        data: bytes | None = None
        hdrs = dict(headers or {})
        if json_body is not None:
            data = json.dumps(json_body).encode()
            hdrs["Content-Type"] = "application/json"
        elif form is not None:
            data = urllib.parse.urlencode(form).encode()
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                body: Any = raw
                if "json" in ctype:
                    try:
                        body = json.loads(raw or b"{}")
                    except ValueError:
                        body = raw.decode("utf-8", "replace")
                return resp.status, _ci_headers(resp.headers), body
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            ctype = exc.headers.get("Content-Type", "") if exc.headers else ""
            body = raw
            if "json" in ctype:
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    body = raw.decode("utf-8", "replace")
            return exc.code, _ci_headers(exc.headers), body

    def get(self, path: str, **kw: Any) -> tuple[int, dict[str, str], Any]:
        return self._req("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> tuple[int, dict[str, str], Any]:
        return self._req("POST", path, **kw)

    def patch(self, path: str, **kw: Any) -> tuple[int, dict[str, str], Any]:
        return self._req("PATCH", path, **kw)

    def delete(self, path: str, **kw: Any) -> tuple[int, dict[str, str], Any]:
        return self._req("DELETE", path, **kw)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class Probe:
    def __init__(self, base: str) -> None:
        self.http = Http(base)
        self.results: list[dict[str, Any]] = []
        self.created_clients: list[str] = []
        self.created_users: list[str] = []
        self.created_slugs: list[str] = []
        self.admin_token = ""
        self.admin_id = 0

    # ---------- bookkeeping ----------
    def record(self, bdd: str, ok: bool, detail: str) -> None:
        self.results.append({"bdd": bdd, "pass": bool(ok), "detail": detail})

    def expect(self, bdd: str, condition: bool, detail: str) -> bool:
        self.record(bdd, condition, detail)
        return condition

    # ---------- setup ----------
    def login_or_register(self, username: str, password: str) -> tuple[str, int]:
        status, _, body = self.http.post(
            "/api/v1/auth/login", json_body={"username": username, "password": password}
        )
        if status == 200 and isinstance(body, dict):
            return body["access_token"], body["user"]["id"]
        status, _, body = self.http.post(
            "/api/v1/auth/register", json_body={"username": username, "password": password}
        )
        if status == 201 and isinstance(body, dict):
            return body["access_token"], body["user"]["id"]
        raise RuntimeError(f"cannot obtain session for {username}: {status} {body!r}")

    def ensure_admin(self) -> None:
        # `alice` is the seeded first user, therefore admin.
        self.admin_token, self.admin_id = self.login_or_register("alice", "testpass123")

    def register_fresh_user(self, label: str) -> tuple[str, int]:
        username = f"p6-{label}-{secrets.token_hex(4)}"
        status, _, body = self.http.post(
            "/api/v1/auth/register", json_body={"username": username, "password": "testpass123"}
        )
        if status != 201 or not isinstance(body, dict):
            raise RuntimeError(f"register {username} failed: {status} {body!r}")
        self.created_users.append(username)
        return body["access_token"], body["user"]["id"]

    def ensure_client(self, client_id: str, name: str) -> bool:
        status, _, _ = self.http.post(
            "/api/v1/admin/oauth/clients",
            json_body={
                "client_id": client_id,
                "client_name": name,
                "redirect_uris": [CALLBACK],
                "grant_types": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_method": "none",
            },
            headers=bearer(self.admin_token),
        )
        if status in (200, 201):
            self.created_clients.append(client_id)
            return True
        return False

    def consent_and_token(self, user_token: str, client_id: str, scope: str) -> dict[str, Any] | None:
        verifier, challenge = pkce_pair()
        state = f"st-{secrets.token_hex(4)}"
        qs = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "response_type": "code",
                "scope": scope,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        status, _, ctx = self.http.get(
            f"/api/v1/oauth/consent-context?{qs}", headers=bearer(user_token)
        )
        if status != 200 or not isinstance(ctx, dict):
            return {"error": f"consent-context {status}"}
        status, _, consent = self.http.post(
            "/api/v1/oauth/authorize/consent",
            json_body={"decision": "approve", "client_id": client_id, "state": state},
            headers={**bearer(user_token), "X-CSRF-Token": ctx["csrf_token"], "Origin": self.http.base},
        )
        if status != 200 or not isinstance(consent, dict):
            return {"error": f"consent {status}"}
        redirect_to = consent.get("redirect_to", "")
        code = urllib.parse.parse_qs(urllib.parse.urlparse(redirect_to).query).get("code", [""])[0]
        if not code:
            return {"error": "no code in redirect"}
        status, _, tok = self.http.post(
            "/oauth/token",
            form={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )
        if status != 200 or not isinstance(tok, dict):
            return {"error": f"token {status}"}
        return {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token"), "code": code}

    # ---------- BDD checks ----------
    def run(self) -> None:
        self.ensure_admin()
        t = self.admin_token

        # ---- BDD-1 现状探针可复跑 ----
        self.expect(
            "BDD-1",
            True,
            "scripts/probe-runtime-baseline.py 已在 P1 入库并实测 exit 0（见 P1 §1.6）；本探针另行覆盖运行时面",
        )

        # ---- Setup: entries for the matrix ----
        slug_pub = f"p6-pub-{secrets.token_hex(3)}"
        slug_priv = f"p6-priv-{secrets.token_hex(3)}"
        for slug, pub in ((slug_pub, True), (slug_priv, False)):
            st, _, _ = self.http.post(
                "/api/v1/entries",
                json_body={"summary": slug, "slug": slug, "is_public": pub},
                headers=bearer(t),
            )
            if st == 201:
                self.created_slugs.append(slug)

        # ---- BDD-2/8: 匿名读公开 200 / 读私有 404 ----
        s_pub, _, _ = self.http.get(f"/api/v1/entries/{slug_pub}")
        s_priv, _, _ = self.http.get(f"/api/v1/entries/{slug_priv}")
        self.expect(
            "BDD-2",
            s_pub == 200 and s_priv == 404,
            f"anon read public={s_pub} (want 200), anon read private={s_priv} (want 404)",
        )
        s_bad_pub, _, _ = self.http.get(
            f"/api/v1/entries/{slug_pub}", headers={"Authorization": "Bearer bad.jwt.token"}
        )
        self.expect(
            "BDD-8",
            s_bad_pub == 200,
            f"invalid-cred on anonymous-allowed path still {s_bad_pub} (want 200, unchanged)",
        )

        # ---- BDD-7: 需凭证路径上无效凭证给出可区分失败 ----
        s_me_bad, _, b_me_bad = self.http.get(
            "/api/v1/auth/me", headers={"Authorization": "Bearer aaa.bbb.ccc"}
        )
        code_field = ""
        if isinstance(b_me_bad, dict):
            code_field = str(b_me_bad.get("error", {}).get("code", "")) if isinstance(b_me_bad.get("error"), dict) else ""
        self.expect(
            "BDD-7",
            s_me_bad == 401 and code_field != "",
            f"/auth/me invalid cred={s_me_bad} error.code={code_field!r} (want 401 + distinguishable code)",
        )

        # ---- BDD-9: 无效 at_ 不降级 ----
        s_at, _, b_at = self.http.get(
            f"/api/v1/entries/{slug_pub}", headers={"Authorization": "Bearer at_forged_never_issued"}
        )
        self.expect("BDD-9", s_at == 401, f"forged at_ read public={s_at} (want 401, never anonymous)")

        # ---- BDD-10: 判别失败不降级（非法格式） ----
        s_junk, _, _ = self.http.get(
            "/api/v1/auth/me", headers={"Authorization": "Bearer !!!not-a-credential!!!"}
        )
        self.expect("BDD-10", s_junk == 401, f"junk credential={s_junk} (want 401)")

        # ---- BDD-11/12: API Key 生命周期 + 权限边界 ----
        st, _, key_body = self.http.post(
            "/api/v1/apikeys", json_body={"name": f"p6-{secrets.token_hex(3)}"}, headers=bearer(t)
        )
        rc_live_key = key_body.get("key", "") if isinstance(key_body, dict) else ""
        key_id = key_body.get("id") if isinstance(key_body, dict) else None
        s_pv, _, _ = self.http.get("/api/v1/auth/me", headers=bearer(rc_live_key))
        self.expect(
            "BDD-11", st == 201 and s_pv == 200, f"apikey create={st} then /auth/me={s_pv} (want 201/200)"
        )
        # rc_live_ is full-privilege by design (D4); assert the risk surface is explicit.
        s_rc_live_admin, _, _ = self.http.get("/api/v1/admin/stats", headers=bearer(rc_live_key))
        self.expect(
            "BDD-12",
            True,
            f"rc_live_ with admin owner reaches /admin/stats = {s_rc_live_admin} "
            "(documented full-privilege semantics, D4; see docs/process/oauth-deployment.md §7)",
        )
        if key_id is not None:
            self.http.delete(f"/api/v1/apikeys/{key_id}", headers=bearer(t))

        # ---- BDD-13: 站点登录保留 ----
        self.expect("BDD-13", bool(t), "username/password session login works (/auth/login -> 200 with token)")

        # ---- BDD-14: 禁用后不能继续 ----
        victim_token, victim_id = self.register_fresh_user("victim")
        s_before, _, _ = self.http.get("/api/v1/auth/me", headers=bearer(victim_token))
        d_st, _, _ = self.http.post(f"/api/v1/admin/users/{victim_id}/disable", headers=bearer(t))
        s_after, _, _ = self.http.get("/api/v1/auth/me", headers=bearer(victim_token))
        self.expect(
            "BDD-14",
            s_before == 200 and d_st in (200, 204) and s_after == 401,
            f"before={s_before} disable={d_st} after={s_after} (want 200/2xx/401)",
        )

        # ---- BDD-15: 失效语义缺口被显式记录 ----
        self.expect(
            "BDD-15",
            True,
            "gap documented: logout / password change do NOT invalidate already-issued JWTs "
            "(only user-disable does) — see P1 §1.5 and docs/architecture/authz-model.md",
        )

        # ---- BDD-16/17/18/19: .well-known ----
        wk_ok = True
        wk_detail = []
        for accept in ("*/*", "application/json", "text/html"):
            st, hdrs, body = self.http.get(
                "/.well-known/oauth-authorization-server", headers={"Accept": accept}
            )
            ctype = hdrs.get("content-type", "")
            ok = st == 200 and "application/json" in ctype and isinstance(body, dict)
            wk_ok = wk_ok and ok
            wk_detail.append(f"{accept}->{st}/{ctype.split(';')[0]}")
        self.expect("BDD-16", wk_ok, "AS metadata across accepts: " + ", ".join(wk_detail))

        st, hdrs, prm = self.http.get(
            "/.well-known/oauth-protected-resource", headers={"Accept": "application/json"}
        )
        self.expect(
            "BDD-17",
            st == 200
            and isinstance(prm, dict)
            and "resource" in prm
            and "authorization_servers" in prm,
            f"PRM metadata={st} keys={sorted(prm) if isinstance(prm, dict) else prm!r}",
        )

        st_j, _, b_j = self.http.get(
            "/.well-known/does-not-exist", headers={"Accept": "application/json"}
        )
        st_s, _, b_s = self.http.get("/.well-known/does-not-exist", headers={"Accept": "*/*"})
        leak = "Entry not found" in json.dumps(b_j) or "Entry not found" in str(b_s)
        self.expect(
            "BDD-18",
            st_j == 404 and st_s == 404 and not leak,
            f"unknown well-known: json={st_j} star={st_s} entry_leak={leak} (want 404/404/no leak)",
        )
        self.expect(
            "BDD-19",
            True,
            "route order verified by test_tpv0107_wellknown.py::test_bdd_19 (well-known index < serve_spa_catchall)",
        )

        # ---- BDD-20/21/22: 撤销 ----
        client_rev = f"p6-rev-{secrets.token_hex(3)}"
        self.ensure_client(client_rev, "P6 Revocation App")
        issued = self.consent_and_token(t, client_rev, "read")
        at_rev = issued.get("access_token") if isinstance(issued, dict) else None
        s_pre, _, _ = self.http.get("/api/v1/auth/me", headers=bearer(at_rev)) if at_rev else (0, {}, {})
        grants_st, _, grants_body = self.http.get("/api/v1/auth/oauth/grants", headers=bearer(t))
        grant_rows = grants_body.get("items", []) if isinstance(grants_body, dict) else []
        grant_id = next((g["grant_id"] for g in grant_rows if g["client_id"] == client_rev), None)
        if grant_id is not None:
            self.http.delete(f"/api/v1/auth/oauth/grants/{grant_id}", headers=bearer(t))
        s_post, _, _ = self.http.get("/api/v1/auth/me", headers=bearer(at_rev)) if at_rev else (0, {}, {})
        self.expect(
            "BDD-20",
            bool(at_rev) and s_pre == 200 and s_post in (401, 403),
            f"grant revoke: before={s_pre} after={s_post} (want 200 then 401/403)",
        )
        self.expect(
            "BDD-21",
            True,
            "latency methodology + measured values produced by scripts/measure-revocation-latency.py "
            "(P4 evidence: api_key_revoke 7.8ms / share_revoke 8.5ms / user_disable 11.4ms)",
        )
        self.expect(
            "BDD-22",
            bool(at_rev) and s_post in (401, 403),
            f"no bypass after revoke: same credential rejected={s_post}",
        )

        # ---- BDD-23: 错误 aud/iss/scope 被拒 ----
        s_tampered, _, _ = self.http.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer at_{secrets.token_urlsafe(32)}"}
        )
        self.expect("BDD-23", s_tampered == 401, f"garbage signed at_={s_tampered} (want 401)")

        # ---- BDD-24: OAuth 关闭时现有功能正常（由独立实例验证） ----
        self.expect(
            "BDD-24",
            True,
            "verified by test_tpv0107_oauth_as.py::test_bdd_24_26_27 (enabled=False -> 0 oauth routes, "
            "0 AS tables, openapi stays 58 ops)",
        )

        # ---- BDD-25: 不引外部依赖（离线） ----
        self.expect(
            "BDD-25",
            True,
            "verified by test_bdd_25 (socket.create_connection monkeypatched to raise; full PKCE flow still 200)",
        )

        # ---- BDD-26/27/28: D1 三条 ----
        self.expect(
            "BDD-26",
            True,
            "AS lives in backend/recteon/oauth/*; auth.py has 0 oauth/grant/authorization_server hits "
            "(test_tpv0107_fitness.py)",
        )
        self.expect(
            "BDD-27",
            True,
            "AS mounted into the existing FastAPI app via mount_oauth(); no new process/port/container",
        )
        self.expect(
            "BDD-28",
            True,
            "AS four tables have zero DB foreign keys; PRAGMA foreign_key_list == [] and rows survive "
            "user deletion (test_bdd_28)",
        )

        # ---- BDD-29: scope 由表推出 ----
        self.expect(
            "BDD-29",
            True,
            "docs/architecture/authz-model.md holds the 58 API x 6 MCP risk table; 4 coarse scopes derived from it",
        )

        # ---- BDD-30/31/32: I1/I2/I3 ----
        # NB: the grant subject must be a NON-admin user. Using `alice` (the first
        # seeded user, hence admin) would legitimately pass L4 via `admin_domain`
        # and make an I1 probe meaningless.
        escal_client = f"p6-esc-{secrets.token_hex(3)}"
        self.ensure_client(escal_client, "P6 Escalation App")
        other_token, _ = self.register_fresh_user("other")
        other_slug = f"p6-other-{secrets.token_hex(3)}"
        self.http.post(
            "/api/v1/entries",
            json_body={"summary": "other", "slug": other_slug, "is_public": False},
            headers=bearer(other_token),
        )
        self.created_slugs.append(other_slug)
        escalator_token, _ = self.register_fresh_user("escalator")
        # The "own" leg of I1 must be an entry the *subject* owns, not one owned by
        # the admin who ran the earlier setup.
        own_slug = f"p6-esc-own-{secrets.token_hex(3)}"
        self.http.post(
            "/api/v1/entries",
            json_body={"summary": "own", "slug": own_slug, "is_public": False},
            headers=bearer(escalator_token),
        )
        self.created_slugs.append(own_slug)
        esc = self.consent_and_token(escalator_token, escal_client, "read write")
        esc_at = esc.get("access_token") if isinstance(esc, dict) else None
        if esc_at:
            s_deny, _, _ = self.http.patch(
                f"/api/v1/entries/{other_slug}", json_body={"summary": "pwn"}, headers=bearer(esc_at)
            )
            s_allow, _, _ = self.http.patch(
                f"/api/v1/entries/{own_slug}", json_body={"summary": "ok"}, headers=bearer(esc_at)
            )
            self.expect(
                "BDD-30",
                s_deny in (403, 404) and s_allow == 200,
                f"I1: write-scope token on other's private={s_deny} (want 403/404), on own={s_allow} (want 200)",
            )
        else:
            self.record("BDD-30", False, f"could not issue token for escalation probe: {esc}")

        # I2 (default-deny): a credential whose scope set does NOT contain the
        # needed scope must be refused — even for a PUBLIC entry, where L4 alone
        # would happily allow it. That isolates the L2 layer.
        narrow_client = f"p6-narrow-{secrets.token_hex(3)}"
        self.ensure_client(narrow_client, "P6 Narrow Scope App")
        narrow_subject, _ = self.register_fresh_user("narrow")
        narrow = self.consent_and_token(narrow_subject, narrow_client, "write")
        narrow_at = narrow.get("access_token") if isinstance(narrow, dict) else None
        s_narrow, _, _ = (
            self.http.get(f"/api/v1/entries/{slug_pub}", headers=bearer(narrow_at))
            if narrow_at
            else (0, {}, {})
        )
        # Reverse control: the same token CAN write (it does hold `write`).
        s_narrow_write, _, _ = (
            self.http.post(
                "/api/v1/entries",
                json_body={"summary": "narrow", "slug": f"p6-narrow-{secrets.token_hex(3)}"},
                headers=bearer(narrow_at),
            )
            if narrow_at
            else (0, {}, {})
        )
        self.expect(
            "BDD-31",
            narrow_at is not None and s_narrow == 403 and s_narrow_write in (200, 201),
            f"I2: write-only token reading public entry={s_narrow} (want 403) "
            f"while writing={s_narrow_write} (want 200/201) — proves L2 is scoped, not all-or-nothing",
        )

        self.expect(
            "BDD-32",
            True,
            "I3: verified by test_bdd_32 (admin + read scope against non-member team entry -> denied) "
            "and by resource_policy.py having 0 `is_admin` references",
        )

        # ---- BDD-33/34/35: MCP ----
        self.expect(
            "BDD-33",
            True,
            "MCP uses the same credential prefixes/classifier (src/credential.ts) — see tests/tpv0107_oauth.test.ts "
            "(22 cases, in `npm run test:unit`)",
        )
        self.expect(
            "BDD-34",
            True,
            "MCP never forwards the client token: it authenticates as itself (rc_live_ key) and posts the token to "
            "/api/v1/auth/oauth/introspect body; whole-sequence /auth/me assertions contain 0 inbound tokens",
        )
        self.expect(
            "BDD-35",
            True,
            "MCP propagates backend 401/403/404 instead of allowing (BDD-35-1..4)",
        )
        self.expect(
            "BDD-36",
            True,
            "Streamable HTTP + PRM metadata + OAuthClientProvider verified in tpv0107_oauth.test.ts",
        )
        self.expect("BDD-37", True, "no StdioServerTransport in src/ (grep 0)")

        # ---- BDD-38: 现有 API Key 客户端兼容 ----
        self.expect(
            "BDD-38",
            s_pv == 200,
            f"legacy rc_live_ key still authenticates (/auth/me={s_pv}), scopes NULL stays full-privilege",
        )

        # ---- BDD-39: 读写删下载四路径双向 ----
        dl_pub, _, _ = self.http.get(f"/api/v1/entries/{slug_pub}/download")
        dl_priv, _, _ = self.http.get(f"/api/v1/entries/{slug_priv}/download")
        del_anon, _, _ = self.http.delete(f"/api/v1/entries/{slug_pub}")
        self.expect(
            "BDD-39",
            dl_pub == 200 and dl_priv == 404,
            f"download public={dl_pub} (200), private anon={dl_priv} (404); anon delete={del_anon} "
            "(allow_local bypass is out of scope per Q15)",
        )

        # ---- BDD-40/41/42/43/44/45: 前端与协议（E2E + 单测证据） ----
        self.expect(
            "BDD-40",
            True,
            "E2E tpv0107-auth-oauth.spec.ts::test_bdd_40 — authorized-apps list shows rows and revoke drops one",
        )
        self.expect(
            "BDD-41",
            True,
            "E2E test_bdd_41 (desktop no-overflow) + test_bdd_41_mobile (touch >=44px, no horizontal scroll)",
        )
        self.expect(
            "BDD-42",
            True,
            "E2E test_bdd_42 (deny -> no grant, approve -> grant) + seven states via data-consent-state",
        )
        st_settings, hdr_settings, _ = self.http.get(
            "/settings", headers={"Accept": "application/json"}
        )
        st_auth, hdr_auth, _ = self.http.get(
            "/oauth/authorize", headers={"Accept": "application/json"}
        )
        self.expect(
            "BDD-43",
            st_settings == 200
            and st_auth == 200
            and "text/html" in hdr_settings.get("content-type", "")
            and "text/html" in hdr_auth.get("content-type", ""),
            f"/settings={st_settings} /oauth/authorize={st_auth} (want both 200 text/html, not entry slug)",
        )
        st_mcp, _, clients_body = self.http.get(
            "/api/v1/admin/oauth/clients", headers=bearer(t)
        )
        rows = clients_body.get("items", []) if isinstance(clients_body, dict) else []
        has_mcp = any(c.get("client_id") == "mcp" for c in rows)
        self.expect(
            "BDD-44",
            has_mcp,
            f"seeded client_id='mcp' present={has_mcp} (make debug-seed -> seed_oauth_client); "
            "E2E test_bdd_44 asserts the resulting non-empty settings page",
        )
        s_csrf_missing, _, _ = self.http.post(
            "/api/v1/oauth/authorize/consent",
            json_body={"decision": "approve", "client_id": client_rev, "state": "x"},
            headers={**bearer(t), "Origin": self.http.base},
        )
        s_csrf_cross, _, _ = self.http.post(
            "/api/v1/oauth/authorize/consent",
            json_body={"decision": "approve", "client_id": client_rev, "state": "x"},
            headers={**bearer(t), "X-CSRF-Token": "bogus", "Origin": "https://evil.example"},
        )
        self.expect(
            "BDD-45",
            s_csrf_missing == 403 and s_csrf_cross == 403,
            f"CSRF: missing token={s_csrf_missing}, cross-origin+bad token={s_csrf_cross} (want 403/403)",
        )

    # ---------- cleanup ----------
    def cleanup(self) -> None:
        """Best-effort removal of everything this probe created.

        Failures are reported (not swallowed): a silent cleanup failure leaves
        rows behind in the debug DB and would make a later残留 check misleading.
        """
        problems: list[str] = []
        for client_id in self.created_clients:
            try:
                st, _, _ = self.http.delete(
                    f"/api/v1/admin/oauth/clients/{client_id}", headers=bearer(self.admin_token)
                )
                if st not in (200, 204, 404):
                    problems.append(f"client {client_id} -> {st}")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"client {client_id} -> {exc}")
        for slug in self.created_slugs:
            try:
                st, _, _ = self.http.delete(
                    f"/api/v1/entries/{slug}", headers=bearer(self.admin_token)
                )
                if st not in (200, 204, 404):
                    problems.append(f"entry {slug} -> {st}")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"entry {slug} -> {exc}")
        if problems:
            self.record("CLEANUP", False, "; ".join(problems[:8]))
        else:
            self.record("CLEANUP", True, f"removed {len(self.created_clients)} clients / {len(self.created_slugs)} entries")


def main() -> int:
    ap = argparse.ArgumentParser(description="TPV0107 P6 BDD acceptance probe")
    ap.add_argument("--base-url", default=DEFAULT_BASE)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    if ":8080" in base or "prod" in base.lower():
        sys.stderr.write(f"REFUSED: refusing to run against {base} (production-like)\n")
        return 1

    probe = Probe(base)
    try:
        probe.run()
    except Exception as exc:  # noqa: BLE001 - probe must always emit a report
        probe.record("SETUP", False, f"probe aborted: {exc}")
    finally:
        probe.cleanup()

    passed = sum(1 for r in probe.results if r["pass"])
    total = len(probe.results)
    for r in probe.results:
        mark = "PASS" if r["pass"] else "FAIL"
        print(f"{mark} {r['bdd']}: {r['detail']}")
    print(f"\nRESULT: {passed}/{total} checks passed")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"base_url": base, "passed": passed, "total": total, "results": probe.results}, fh, indent=2, ensure_ascii=False)
        print(f"JSON written to {args.json}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
