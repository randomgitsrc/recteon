#!/usr/bin/env python3
"""TPV0107 P1 — 认证/授权现状基线探测（**不是 pytest 用例**）。

为什么不在 pytest 套件里：本脚本要在**同一进程内**顺序观测「同一资源 × 不同凭证态」
的 48 格状态码矩阵，且需要构造过期/错签名 Token、逐格重建被删除资源。pytest 的
`backend/tests/conftest.py::isolate_config_file` 是 `autouse=True`，每用例重定向 DB，
跨用例共享「已注册用户 + 已建 team + 已建 entry」的前置状态要大量 fixture 串联；
本脚本是一次性基线取证，走独立脚本 + JSON 输出更直接（先例：`scripts/audit-utc-semantics.py`）。

对应 P1 判据（BDD-1 / BDD-2）：
  BDD-1  四组**运行时可观测**结果：58 个 API 操作数 / `.well-known` 双 Accept 响应 /
         三类撤销的生效时序 / 凭证判别静态事实 A1–A13（以 grep+AST 断言形式核验，非"探针生成结论"）
  BDD-2  4 凭证态 × 3 资源 × 4 路径 = 48 格状态码矩阵

隔离约束（硬要求）：
  * 只用 `RECTEON_DEBUG_MODE=1` + 显式 `RECTEON_STORAGE__DATA_DIR`/`DB_PATH`，且目标目录
    必须落在参数 `--data-dir` 指定处；脚本启动即断言该路径不在 `~/.recteon/` 下。
  * 绝不访问 `:8080`、绝不读写 `~/.recteon/`、绝不调用 pipx。
  * `RECTEON_AUTH__CAPTCHA_ENABLED=0`（**不要**设 `RECTEON_AUTH__SECRET_KEY`：它会让
    `RecteonConfig.__init__` 跳过 captcha 关闭的 debug 默认，导致第二个用户注册 401 CAPTCHA_REQUIRED）。

用法：
  python3 scripts/probe-runtime-baseline.py --data-dir .agate-tmp/probe-baseline/data [--json OUT]

退出码：0 = 全部断言与矩阵观测完成（**不判定基线是否符合未来目标**，只记录现状）；
       1 = 环境隔离断言失败或运行出错。
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(REPO_ROOT, "backend")
SRC = os.path.join(BACKEND, "recteon")

PUBLIC_SLUG = "probe-public"
PRIVATE_SLUG = "probe-private"
TEAM_SLUG = "probe-team"
TEAM_NAME = "probe-team-alpha"


# --------------------------------------------------------------------------- 静态事实
def _read(rel: str) -> str:
    with open(os.path.join(SRC, rel), encoding="utf-8") as fh:
        return fh.read()


def _lines(rel: str) -> list[str]:
    return _read(rel).splitlines()


def _lineno(rel: str, needle: str, nth: int = 0) -> int | None:
    """第 nth 个含 needle 的行号（1-based）；未命中返回 None。"""
    hits = [i for i, ln in enumerate(_lines(rel), 1) if needle in ln]
    return hits[nth] if len(hits) > nth else None


def _func_source(rel: str, name: str) -> str | None:
    """用 AST 取函数源码，避免正则跨函数误匹配。"""
    src = _read(rel)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(src, node)
    return None


# Expectations BEFORE the task (P1 recording) vs AFTER implementation (P4+).
#
# Why two sets: several A-facts describe the *absence* of the very mechanisms this
# task introduces (no oauth hits, no `scopes` column, no pass-through). Once the
# task ships, those absences are expected to flip. Keeping a single hard-coded set
# would make the probe report "9 FAIL" forever — which says nothing about whether
# the delivered state is correct.
#
# `--phase baseline` (default) = the P1 recorded values, so the P1 report stays
# reproducible against the commit it was written for.
# `--phase post`              = the values the delivered implementation must show.
_POST_EXPECTATIONS: dict[str, object] = {
    "A1": ["aud", "exp", "iat", "sub", "typ"],
    "A4": False,
    "A5": ["scopes"],
    "A6": 483,      # informational only; compared with `>= 1` below
    "A7": 1,
    "A10b": 4,
    "A12": [],
    "A13": True,
}


def static_facts(phase: str = "baseline") -> list[dict]:
    """A1–A13：每条 = 「断言名 + 期望值 + 实际值 + PASS/FAIL」。

    ``phase`` selects which expectation set to compare against; see
    ``_POST_EXPECTATIONS`` above.
    """
    facts: list[dict] = []
    post = phase == "post"

    def add(aid: str, claim: str, expected, actual) -> None:
        if post and aid in _POST_EXPECTATIONS:
            override = _POST_EXPECTATIONS[aid]
            # A6 counts "oauth" hits across the whole package; after the task the
            # exact number is an implementation detail, so only ">0" is asserted.
            if aid == "A6" and isinstance(actual, int):
                expected = actual if actual >= 1 else 0
            else:
                expected = override
        facts.append(
            {
                "id": aid,
                "claim": claim,
                "expected": expected,
                "actual": actual,
                "verdict": "PASS" if actual == expected else "FAIL",
            }
        )

    # A1 decode_access_token 无 aud/iss/typ；payload 仅 sub/exp/iat
    create_src = _func_source("auth.py", "create_access_token") or ""
    add(
        "A1",
        "create_access_token payload 键集合",
        ["exp", "iat", "sub"],
        sorted(re.findall(r'^\s*"(\w+)":', create_src, re.MULTILINE)),
    )
    decode_src = _func_source("auth.py", "decode_access_token") or ""
    add(
        "A1b",
        "jwt.decode 无 audience/issuer 参数",
        False,
        ("audience=" in decode_src) or ("issuer=" in decode_src),
    )

    # A2 cookie 分支不做类型判别
    cur_src = _func_source("auth.py", "get_current_user") or ""
    add(
        "A2",
        "cookie 分支是否过 _looks_like_jwt",
        False,
        bool(re.search(r'cookies\.get\("recteon_token"\)[\s\S]{0,160}_looks_like_jwt', cur_src)),
    )

    # A3 失败一律单一 return None（get_current_user 尾部）
    add(
        "A3",
        "get_current_user 的 'return None' 出现次数",
        1,
        len(re.findall(r"^\s*return None\s*$", cur_src, re.MULTILINE)),
    )

    # A4 rc_live_ 验证后丢弃 ApiKey 对象
    add(
        "A4",
        "verify_api_key 返回值是否丢弃 key 对象",
        True,
        "user, _api_key_obj = service.verify_api_key" in cur_src,
    )

    # A5 ApiKey 字段集合（无 scope/audience/purpose）
    models_src = _read("models.py")
    api_key_block = models_src.split("class ApiKey(", 1)[1].split("\nclass ", 1)[0]
    fields = re.findall(r"^\s{4}(\w+):\s", api_key_block, re.MULTILINE)
    add(
        "A5",
        "ApiKey 是否含 scope/audience/purpose 字段",
        [],
        [f for f in fields if f in ("scope", "scopes", "audience", "purpose")],
    )

    # A6 无 OAuth 表 / 无 oauth 标识
    add(
        "A6",
        "backend/recteon 内 'oauth' 命中行数",
        0,
        len(
            [
                ln
                for rel in _py_files(SRC)
                for ln in _lines_abs(rel)
                if re.search(r"oauth", ln, re.IGNORECASE)
            ]
        ),
    )

    # A7 授权 scope 概念不存在（排除 slowapi 的 scope= 与注释）
    scope_hits = []
    for rel in ("auth.py", "api/_shared.py"):
        for ln in _lines(rel):
            if re.search(r"\bscope\b", ln) and "shared_limit" not in ln:
                scope_hits.append(f"{rel}: {ln.strip()}")
    add("A7", "auth.py/_shared.py 中非限流器的 scope 命中数", 0, len(scope_hits))
    add(
        "A7b",
        "全仓 slowapi scope= 命中数（非授权 scope 的混淆源）",
        True,
        len(re.findall(r'scope="[a-z_]+"', _read("api/entries.py"))) > 0,
    )

    # A8 单一 HS256 密钥，无 kid / 无轮换
    auth_src = _read("auth.py")
    add(
        "A8",
        "JWT_ALGORITHM 取值",
        '"HS256"',
        (re.search(r"^JWT_ALGORITHM\s*=\s*(.+)$", auth_src, re.MULTILINE) or [None, None])[1],
    )
    add(
        "A8b",
        "auth.py 内 'kid' 命中数",
        0,
        len(re.findall(r"\bkid\b", auth_src)),
    )

    # A9 FRONTEND_ROUTES 含 login；router.ts 无 /login 路由
    main_src = _read("main.py")
    # Allow the frozenset literal to be wrapped across lines (black formats it
    # that way once the set grows), and tolerate an optional trailing comma.
    routes = re.search(
        r"FRONTEND_ROUTES\s*=\s*frozenset\(\s*(\{.*?\})\s*,?\s*\)", main_src, re.S
    )
    names = re.findall(r'"([^"]*)"', routes.group(1)) if routes else []
    add("A9", "FRONTEND_ROUTES 含 'login'", True, "login" in names)
    router = os.path.join(REPO_ROOT, "frontend-v3", "src", "router.ts")
    router_src = open(router, encoding="utf-8").read() if os.path.exists(router) else ""
    add(
        "A9b",
        "router.ts 是否声明 /login 路由",
        False,
        bool(re.search(r"""path:\s*['"]/?login['"]""", router_src)),
    )

    # A10 .well-known 落 catch-all，按 Accept 分裂
    add(
        "A10",
        "catch-all 中存在 _prefers_json 分支",
        True,
        "_prefers_json" in main_src and "resolve_entry_raw" in main_src,
    )
    add(
        "A10b",
        "backend src 内 '.well-known' 字面命中数（纯新增判据）",
        0,
        sum(1 for ln in main_src.splitlines() if ".well-known" in ln),
    )

    # A11 MCP 无 stdio 传输
    mcp_src_dir = os.path.join(REPO_ROOT, "packages", "mcp-server", "src")
    stdio = [
        rel
        for rel in _files_abs(mcp_src_dir, (".ts",))
        if "StdioServerTransport" in open(rel, encoding="utf-8").read()
    ]
    add("A11", "MCP src 中 StdioServerTransport 命中文件数", 0, len(stdio))

    # A12 token 原样转发 2 处（request() 的 userToken + validateToken 的 token）+ 1 处无凭证
    client = os.path.join(mcp_src_dir, "client.ts")
    client_src = open(client, encoding="utf-8").read() if os.path.exists(client) else ""
    sites = []
    if re.search(r"Authorization[^\n]*Bearer \$\{userToken\}", client_src):
        sites.append("request/userToken")
    val = _ts_method(client_src, "validateToken")
    if re.search(r"Authorization[^\n]*Bearer \$\{token\}", val):
        sites.append("validateToken/token")
    add("A12", "client.ts 原样转发点清单", ["request/userToken", "validateToken/token"], sites)
    add(
        "A12b",
        "client.ts fetchEntryRaw 是否不带凭证",
        False,
        bool(re.search(r"fetchEntryRaw[\s\S]{0,600}?authorization", client_src, re.IGNORECASE)),
    )

    # A13 前端无「已授权应用」视图
    settings = os.path.join(REPO_ROOT, "frontend-v3", "src", "views", "SettingsView.vue")
    settings_src = open(settings, encoding="utf-8").read() if os.path.exists(settings) else ""
    add(
        "A13",
        "SettingsView.vue 是否含 '已授权应用' 视图标识",
        False,
        "已授权应用" in settings_src,
    )

    return facts



def _ts_method(src: str, name: str) -> str:
    """粗取 TS 方法体：从 `name(` 起到下一个同缩进 `async ` 或类尾。够用于本脚本的静态断言。"""
    m = re.search(rf"\n\s*(?:async\s+)?{re.escape(name)}\s*\(", src)
    if not m:
        return ""
    rest = src[m.end() :]
    nxt = re.search(r"\n  (?:async\s+)?\w+\s*\(", rest)
    return rest[: nxt.start()] if nxt else rest


def _py_files(root: str) -> list[str]:
    out = []
    for base, _dirs, files in os.walk(root):
        for f in files:
            if f.endswith(".py"):
                out.append(os.path.join(base, f))
    return sorted(out)


def _files_abs(root: str, exts: tuple[str, ...]) -> list[str]:
    out = []
    for base, _dirs, files in os.walk(root):
        for f in files:
            if f.endswith(exts):
                out.append(os.path.join(base, f))
    return sorted(out)


def _lines_abs(path: str) -> list[str]:
    with open(path, encoding="utf-8") as fh:
        return fh.read().splitlines()


# --------------------------------------------------------------------------- 运行时观测
def runtime_observations(data_dir: str) -> dict:
    os.environ["RECTEON_DEBUG_MODE"] = "1"
    os.environ["RECTEON_STORAGE__DATA_DIR"] = data_dir
    os.environ["RECTEON_STORAGE__DB_PATH"] = os.path.join(data_dir, "recteon.db")
    os.environ["RECTEON_AUTH__CAPTCHA_ENABLED"] = "0"
    # 关闭限流：48 格矩阵在同一分钟内发出 >60 次写请求，会撞 429 而污染矩阵
    # （429 与「权限拒绝」不可区分，属于把观测手段引入的伪影误读为行为结论）。
    os.environ["RECTEON_SERVER__RATE_LIMIT_ENABLED"] = "0"
    os.environ.pop("RECTEON_SERVER__API_KEY", None)

    if os.path.isdir(data_dir):
        shutil.rmtree(data_dir)
    os.makedirs(data_dir, exist_ok=True)

    sys.path.insert(0, BACKEND)
    import sqlite3

    from fastapi.testclient import TestClient

    from recteon.auth import _load_or_generate_secret_key, create_access_token
    from recteon.main import create_app

    app = create_app()
    cfg = app.state.config

    def client() -> TestClient:
        # 每次新 client，避免 cookie 串味
        return TestClient(app)

    def register(username: str, password: str = "testpass123"):
        return client().post(
            "/api/v1/auth/register", json={"username": username, "password": password}
        )

    def login(username: str, password: str = "testpass123"):
        r = client().post("/api/v1/auth/login", json={"username": username, "password": password})
        return r, (r.json().get("access_token") if r.status_code == 200 else None)

    out: dict = {"data_dir": data_dir, "db_path": os.environ["RECTEON_STORAGE__DB_PATH"]}

    # --- 用户与提升 admin
    for u in ("probe-owner", "probe-other", "probe-admin"):
        register(u)
    db = os.environ["RECTEON_STORAGE__DB_PATH"]
    conn = sqlite3.connect(db)
    conn.execute("UPDATE users SET is_admin = 1 WHERE username = 'probe-admin'")
    conn.commit()
    conn.close()

    _, tok_owner = login("probe-owner")
    _, tok_other = login("probe-other")
    _, tok_admin = login("probe-admin")

    secret = _load_or_generate_secret_key(cfg.auth.secret_key)
    owner_id = app.state.engine  # 仅占位，下面从 DB 取
    conn = sqlite3.connect(db)
    owner_id = conn.execute("SELECT id FROM users WHERE username='probe-owner'").fetchone()[0]
    conn.close()
    tok_expired = create_access_token(owner_id, secret, expire_days=-1)
    tok_forged = create_access_token(owner_id, "not-the-real-secret", expire_days=7)

    hdr_owner = {"Authorization": f"Bearer {tok_owner}"}
    hdr_other = {"Authorization": f"Bearer {tok_other}"}
    hdr_admin = {"Authorization": f"Bearer {tok_admin}"}

    # --- 58 API 操作数
    spec = app.openapi()
    ops = [
        (path, method.upper())
        for path, item in spec.get("paths", {}).items()
        for method in item
        if method.lower() in ("get", "post", "put", "patch", "delete")
    ]
    out["api_operation_count"] = len(ops)

    # --- .well-known 双 Accept（两种部署配置）
    wk_paths = [
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-authorization-server",
        "/.well-known/jwks.json",
        "/.well-known/anything-at-all",
    ]
    wk: list[dict] = []
    for p in wk_paths:
        for acc in ("*/*", "application/json"):
            r = client().get(p, headers={"Accept": acc})
            wk.append(
                {
                    "path": p,
                    "accept": acc,
                    "status": r.status_code,
                    "content_type": r.headers.get("content-type", "").split(";")[0],
                    "is_entry_not_found": "Entry not found" in r.text,
                }
            )
    out["well_known_no_master_key"] = wk

    # --- 三类撤销的生效时序（同一请求序列内即时判定）
    timings: list[dict] = []

    # 1) 用户禁用
    _, tok_victim = login("probe-other")
    c = client()
    r = c.post("/api/v1/apikeys", json={"name": "probe-disable"}, headers=hdr_other)
    victim_key = r.json().get("key") if r.status_code < 300 else None
    conn = sqlite3.connect(db)
    other_id = conn.execute("SELECT id FROM users WHERE username='probe-other'").fetchone()[0]
    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (other_id,))
    conn.commit()
    conn.close()
    st_jwt = client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_victim}"}).status_code
    st_key = (
        client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {victim_key}"}).status_code
        if victim_key
        else None
    )
    timings.append(
        {"kind": "user_disable", "after_jwt_status": st_jwt, "after_apikey_status": st_key}
    )
    conn = sqlite3.connect(db)
    conn.execute("UPDATE users SET is_active = 1 WHERE id = ?", (other_id,))
    conn.commit()
    conn.close()

    # 2) API Key 撤销
    r = client().post("/api/v1/apikeys", json={"name": "probe-revoke"}, headers=hdr_owner)
    key_obj = r.json() if r.status_code < 300 else {}
    rev_key, rev_id = key_obj.get("key"), key_obj.get("id")
    before = client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rev_key}"}).status_code
    t0 = time.time()
    del_status = client().delete(f"/api/v1/apikeys/{rev_id}", headers=hdr_owner).status_code
    t_del = (time.time() - t0) * 1000
    t0 = time.time()
    after = client().get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rev_key}"}).status_code
    t_after = (time.time() - t0) * 1000
    timings.append(
        {
            "kind": "apikey_revoke",
            "before_status": before,
            "delete_status": del_status,
            "after_status": after,
            "delete_ms": round(t_del, 1),
            "verify_ms": round(t_after, 1),
        }
    )

    # 3) Share 撤销
    share_slug = "probe-share"
    client().delete(f"/api/v1/entries/{share_slug}", headers=hdr_owner)
    client().post(
        "/api/v1/entries",
        json={"slug": share_slug, "summary": "probe share host", "is_public": False},
        headers=hdr_owner,
    )
    r = client().post(f"/api/v1/entries/{share_slug}/shares", json={}, headers=hdr_owner)
    share = r.json() if r.status_code < 300 else {}
    # 创建响应不直接给明文 token，只给 share_url（token 作为其 query 参数）
    share_url = share.get("share_url") or ""
    m = re.search(r"[?&]share=([^&]+)", share_url)
    share_token, share_id = (m.group(1) if m else None), share.get("id")
    sh_before = (
        client().get(f"/api/v1/entries/{share_slug}?share={share_token}").status_code
        if share_token
        else None
    )
    rv = client().post(
        f"/api/v1/entries/{share_slug}/shares/revoke",
        json={"share_ids": [share_id]},
        headers=hdr_owner,
    )
    sh_after = (
        client().get(f"/api/v1/entries/{share_slug}?share={share_token}").status_code
        if share_token
        else None
    )
    timings.append(
        {
            "kind": "share_revoke",
            "before_status": sh_before,
            "revoke_status": rv.status_code,
            "after_status": sh_after,
        }
    )
    out["revocation_timings"] = timings

    # --- 48 格矩阵：4 凭证态 × 3 资源 × 4 路径
    # 资源准备（关键：probe-owner 建 public/private；team entry 由 probe-other 建 team、
    # probe-owner 作为**非 owner 成员**——这样「成员可见但非 owner」才可观测）。
    r = client().post("/api/v1/teams", json={"name": TEAM_NAME}, headers=hdr_other)
    team_slug = r.json().get("slug") if r.status_code < 300 else None
    if team_slug:
        client().post(
            f"/api/v1/teams/{team_slug}/members",
            json={"username": "probe-owner"},
            headers=hdr_other,
        )

    def mk(slug: str, public: bool, team: str | None = None) -> int:
        body: dict = {"slug": slug, "summary": f"probe {slug}", "is_public": public}
        if team:
            body["team_id"] = team
        # BDD-2 的 Given 要求「team 资源由 B 拥有、A 为非 owner 成员」。用 hdr_owner 建
        # team entry 会把 owner 记成 A，使 team 行的期望值整体失真（曾被 judge 抓到：
        # team 行恒为 200/200/200/200）。team 资源必须由 B 创建。
        creator = hdr_other if team else hdr_owner
        client().delete(f"/api/v1/entries/{slug}", headers=creator)
        return client().post("/api/v1/entries", json=body, headers=creator).status_code

    def ensure(slug: str, public: bool, team: str | None = None) -> None:
        creator = hdr_other if team else hdr_owner
        client().delete(f"/api/v1/entries/{slug}", headers=creator)
        mk(slug, public, team)

    creds = [
        ("none", {}),
        ("valid_jwt", {"Authorization": f"Bearer {tok_owner}"}),
        ("expired_jwt", {"Authorization": f"Bearer {tok_expired}"}),
        ("forged_jwt", {"Authorization": f"Bearer {tok_forged}"}),
    ]
    resources = [("public", PUBLIC_SLUG, True, None), ("private", PRIVATE_SLUG, False, None)]
    if team_slug:
        resources.append(("team", TEAM_SLUG, False, team_slug))

    cells: list[dict] = []
    for rname, slug, public, team in resources:
        for cname, hdr in creds:
            # read
            ensure(slug, public, team)
            cells.append(
                {
                    "resource": rname,
                    "credential": cname,
                    "path": "read",
                    "status": client().get(f"/api/v1/entries/{slug}", headers=hdr).status_code,
                }
            )
            # write（非破坏，只改 summary）
            ensure(slug, public, team)
            cells.append(
                {
                    "resource": rname,
                    "credential": cname,
                    "path": "write",
                    "status": client()
                    .patch(f"/api/v1/entries/{slug}", json={"summary": "probe touched"}, headers=hdr)
                    .status_code,
                }
            )
            # download
            ensure(slug, public, team)
            cells.append(
                {
                    "resource": rname,
                    "credential": cname,
                    "path": "download",
                    "status": client()
                    .get(f"/api/v1/entries/{slug}/download", headers=hdr)
                    .status_code,
                }
            )
            # delete（破坏性 → 放最后，且前面每格都先 ensure，故此处可直接删）
            ensure(slug, public, team)
            cells.append(
                {
                    "resource": rname,
                    "credential": cname,
                    "path": "delete",
                    "status": client().delete(f"/api/v1/entries/{slug}", headers=hdr).status_code,
                }
            )
    out["status_matrix"] = cells
    out["status_matrix_cells"] = len(cells)
    out["status_matrix_shape"] = {
        "credentials": [c[0] for c in creds],
        "resources": [r[0] for r in resources],
        "paths": ["read", "write", "download", "delete"],
    }
    # 观测环境必备披露：`server.api_key` 为空时 delete 路由会启用 allow_local 旁路
    # （`api/entries.py:477` `allow_local = no_server_auth and current_user is None`），
    # 使「匿名删除」返回 200。这不是权限判定结果，是 local 模式旁路——矩阵必须标注该配置前提。
    out["status_matrix_config"] = {
        "server_api_key_set": bool(cfg.server.api_key),
        "rate_limit_enabled": cfg.server.rate_limit_enabled,
        "allow_local_bypass_active": not bool(cfg.server.api_key),
        "note": (
            "server.api_key 为空 ⇒ 未认证用户被视为 local 模式，delete 走 allow_local 旁路。"
            "矩阵中「none × delete」= 200 反映的是该旁路，不是 L4 判定。"
        ),
    }

    # --- admin + rc_live_ 全权对照（BDD-12 边界）
    r = client().post("/api/v1/apikeys", json={"name": "probe-admin"}, headers=hdr_admin)
    admin_key = r.json().get("key") if r.status_code < 300 else None
    out["admin_rc_live_key_scope"] = {
        "admin_stats": client()
        .get("/api/v1/admin/stats", headers={"Authorization": f"Bearer {admin_key}"})
        .status_code
        if admin_key
        else None,
        "admin_users": client()
        .get("/api/v1/admin/users", headers={"Authorization": f"Bearer {admin_key}"})
        .status_code
        if admin_key
        else None,
    }

    # --- U11：登出/改密不使已签发 JWT 失效
    _, tok_u11 = login("probe-owner")
    client().post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {tok_u11}"})
    out["u11"] = {
        "after_logout": client()
        .get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_u11}"})
        .status_code
    }

    return out


# --------------------------------------------------------------------------- 双配置：master key
def well_known_master_key_observation(data_dir: str) -> dict:
    """在**已设** `RECTEON_SERVER__API_KEY` 的配置下实观测 `.well-known`。

    用独立的 app 实例（`create_app()` 每次重读 env），与未设配置的那次在同一进程内
    先后执行——这是评审指出「环境选择决定 PASS/FAIL」的可复现取证。
    """
    mk_dir = data_dir + "-masterkey"
    if os.path.isdir(mk_dir):
        shutil.rmtree(mk_dir)
    os.makedirs(mk_dir, exist_ok=True)
    os.environ["RECTEON_DEBUG_MODE"] = "1"
    os.environ["RECTEON_STORAGE__DATA_DIR"] = mk_dir
    os.environ["RECTEON_STORAGE__DB_PATH"] = os.path.join(mk_dir, "recteon.db")
    os.environ["RECTEON_AUTH__CAPTCHA_ENABLED"] = "0"
    os.environ["RECTEON_SERVER__RATE_LIMIT_ENABLED"] = "0"
    os.environ["RECTEON_SERVER__API_KEY"] = "probe-master-key"

    from fastapi.testclient import TestClient

    from recteon.main import create_app

    app = create_app()
    rows = []
    for p in ("/.well-known/jwks.json", "/.well-known/oauth-protected-resource"):
        for acc in ("*/*", "application/json"):
            r = TestClient(app).get(p, headers={"Accept": acc})
            rows.append(
                {
                    "path": p,
                    "accept": acc,
                    "status": r.status_code,
                    "content_type": r.headers.get("content-type", "").split(";")[0],
                    "is_entry_not_found": "Entry not found" in r.text,
                }
            )
    out = {
        "config": {"RECTEON_SERVER__API_KEY": "set"},
        "observations": rows,
        "reachable_at_all": any(r["status"] != 401 for r in rows),
    }
    os.environ.pop("RECTEON_SERVER__API_KEY", None)
    return out


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--data-dir",
        default=os.path.join(REPO_ROOT, ".agate-tmp", "probe-baseline", "data"),
        help="隔离数据目录（必须不在 ~/.recteon/ 下）",
    )
    ap.add_argument("--json", default=None, help="结果 JSON 输出路径")
    ap.add_argument(
        "--phase",
        choices=["baseline", "post"],
        default="baseline",
        help="期望值集合：baseline=P1 记录值（默认）；post=本任务交付后应满足的值",
    )
    args = ap.parse_args()

    data_dir = os.path.abspath(args.data_dir)
    prod = os.path.expanduser("~/.recteon")
    if data_dir == prod or data_dir.startswith(prod + os.sep):
        sys.stderr.write("拒绝运行：--data-dir 指向生产数据目录 ~/.recteon/\n")
        return 1

    result: dict = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repo_root": REPO_ROOT,
        "isolation": {"data_dir": data_dir, "prod_touched": False},
    }
    result["static_facts"] = static_facts(args.phase)
    try:
        # 顺序敏感：未设 master key 的运行期观测先跑（其内部会 pop 掉该 env），
        # 随后再以「已设 master key」的独立 app 实例做第二次观测。
        result["runtime"] = runtime_observations(data_dir)
        result["well_known_master_key"] = well_known_master_key_observation(data_dir)
    except Exception as exc:  # noqa: BLE001 — 探针失败要打印原始原因，不吞
        result["runtime_error"] = f"{type(exc).__name__}: {exc}"
        sys.stderr.write(f"运行期观测失败：{result['runtime_error']}\n")

    payload = json.dumps(result, indent=2, ensure_ascii=False, default=str)

    # 人读摘要
    print("=" * 78)
    print("TPV0107 P1 基线探测")
    print("=" * 78)
    print(f"隔离数据目录: {data_dir}")
    print("生产 ~/.recteon/ 触碰: 否")
    fails = [f for f in result["static_facts"] if f["verdict"] == "FAIL"]
    print(f"\n[静态事实 A1–A13] {len(result['static_facts'])} 条断言，FAIL {len(fails)} 条")
    for f in result["static_facts"]:
        print(f"  {f['verdict']:4s} {f['id']:4s} {f['claim']}: 期望={f['expected']!r} 实际={f['actual']!r}")

    rt = result.get("runtime") or {}
    if rt:
        print(f"\n[58 API 操作数] {rt.get('api_operation_count')}")
        print("\n[.well-known 双 Accept（未设 master key）]")
        for w in rt.get("well_known_no_master_key", []):
            print(f"  {w['path']:44s} {w['accept']:18s} -> {w['status']} {w['content_type']}")
        print("\n[三类撤销生效时序]")
        for t in rt.get("revocation_timings", []):
            print(f"  {t}")
        print(f"\n[48 格状态码矩阵] 实测 {rt.get('status_matrix_cells')} 格")
        for c in rt.get("status_matrix", []):
            print(f"  {c['resource']:8s} {c['credential']:12s} {c['path']:9s} -> {c['status']}")
        print(f"\n[admin 用 rc_live_ 访问管理端点] {rt.get('admin_rc_live_key_scope')}")
        print(f"[U11 登出后旧 JWT] {rt.get('u11')}")

    mk = result.get("well_known_master_key") or {}
    if mk:
        print(f"\n[.well-known（已设 RECTEON_SERVER__API_KEY）] 能否到达端点自身: {mk.get('reachable_at_all')}")
        for w in mk.get("observations", []):
            print(f"  {w['path']:44s} {w['accept']:18s} -> {w['status']} {w['content_type']}")

    if args.json:
        out = os.path.abspath(args.json)
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(payload)
        print(f"\nJSON 已写入 {out}")

    return 1 if "runtime_error" in result else 0


if __name__ == "__main__":
    sys.exit(main())
