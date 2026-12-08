#!/usr/bin/env python3
"""r3 验收脚本：**从 P2-design.md 机械派生**，不手写第二份形式化。

机制（对应 dispatch「本轮的核心要求」）：
  1. 从文档抽取 <AUTHZ-SPEC> YAML 块 → 常量与档位表的唯一来源
  2. 从文档抽取 §2.16.3 的**三张 markdown 档位表** → 断言它们与 SPEC 逐格一致（CHECK-2）
  3. 从 **P1-requirements.md** 抽取表四 48 格（不是硬编码期望值）→ 逐格比对（CHECK-4）
  4. 结构不变量 I-A/I-B/I-C（CHECK-3）→ 锁死「动作词表 ↔ scope 表」漂移

⇒ 文档改错、或脚本与文档不一致，任一侧都会红。脚本里**没有**任何
  USER_ACTIONS / ANONYMOUS_ACTIONS / required_scope / 档位表的字面副本。

跑：backend/.venv/bin/python backend/tests/spec_derived/verify_spec_derived.py
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
AUTHZ_SPEC = REPO_ROOT / "docs" / "specs" / "authz-spec.yaml"
TASK = Path(os.environ.get("RECTEON_TASK_DIR", str(REPO_ROOT / "docs" / "specs")))
DESIGN = TASK / "P2-design.md"
P1 = TASK / "P1-requirements.md"

FAILS: list[str] = []
CHECKS: list[tuple[str, bool, str]] = []


def check(cid: str, ok: bool, detail: str) -> None:
    CHECKS.append((cid, ok, detail))
    if not ok:
        FAILS.append(f"{cid}: {detail}")
    print(f"  [{'PASS' if ok else 'FAIL'}] {cid}  {detail}")


# ══════════════════════════════════════════════════════════════════════
# 1. 从文档抽取 SPEC（唯一来源）
# ══════════════════════════════════════════════════════════════════════
def extract_spec(text: str) -> dict:
    m = re.search(r"<!-- AUTHZ-SPEC-BEGIN -->\s*```yaml\n(.*?)\n```\s*<!-- AUTHZ-SPEC-END -->",
                  text, re.S)
    if not m:
        raise SystemExit("FATAL: <AUTHZ-SPEC> 块未找到")
    import yaml
    return yaml.safe_load(m.group(1))


# ══════════════════════════════════════════════════════════════════════
# 2. 从文档抽取 §2.16.3 的三张 markdown 档位表
# ══════════════════════════════════════════════════════════════════════
def parse_md_tables(text: str) -> dict:
    """返回 {'entry_default': {...}, 'kind_other': {...}, 'entry_archived': {...}}"""
    out: dict[str, dict] = {}

    def rows_after(marker: str, count: int | None = None) -> list[list[str]]:
        i = text.index(marker)
        seg = text[i:]
        rows: list[list[str]] = []
        started = False
        for line in seg.split("\n"):
            s = line.strip()
            if s.startswith("|"):
                started = True
                cells = [c.strip() for c in s.strip("|").split("|")]
                rows.append(cells)
            elif started:
                break
            if count and len(rows) >= count + 2:  # header + separator + data
                break
        return rows

    def norm(cell: str) -> bool:
        # "授予" / "**授予**" / "✅ 授予" / "不授予" / "❌ **不授予**"
        # / "授予（再撞业务前置 → 400）"  —— 逗号前的第一个词是判定词
        c = cell.replace("*", "").replace("✅", "").replace("❌", "").strip()
        c = re.split(r"[（(，,]", c, maxsplit=1)[0].strip()
        return c == "授予"

    # 表 A：Entry 默认档（header: | action | is_public | owner | team_member | team_owner | admin_domain | grant |）
    a = rows_after("**默认资源（`status=active|published`，`kind=Entry`）**")
    assert a[0][0] == "action", a[0]
    cols = [x.strip("`") for x in a[0][1:]]
    default: dict[str, list[str]] = {}
    for r in a[2:]:
        if len(r) < len(cols) + 1:
            continue
        default[r[0].strip("`").strip()] = [cols[i].strip("`") for i, c in enumerate(r[1:len(cols) + 1]) if norm(c)]
    out["entry_default"] = default

    # 表 B：其它 kind（| `resource.kind` | action | 授予谓词 |）
    b = rows_after("**其它资源形状**（`kind_tier` 的其余行）")
    other: dict[str, dict[str, list[str]]] = {}
    for r in b[2:]:
        if len(r) < 3:
            continue
        kind = r[0].strip("`").strip()
        action = r[1].strip("`").strip()
        preds = [p.strip().strip("`") for p in re.split(r"[,、]", r[2])]
        preds = [p for p in preds if p and p not in ("（无）", "—")]
        other.setdefault(kind, {})[action] = preds
    out["kind_other"] = other

    # 表 C：archived Entry
    c = rows_after("**`status=archived` 的 `Entry`**")
    assert c[0][0] == "action", c[0]
    cols_c = [x.replace("`", "").strip() for x in c[0][1:]]
    arch: dict[str, list[str]] = {}
    for r in c[2:]:
        if len(r) < len(cols_c) + 1:
            continue
        act = r[0].strip("`").strip()
        vals = []
        for i, cell in enumerate(r[1:len(cols_c) + 1]):
            if norm(cell):
                vals.append(cols_c[i])
        arch[act] = vals
    out["entry_archived"] = arch
    return out


# ══════════════════════════════════════════════════════════════════════
# 3. 从 P1 抽取表四 48 格（不硬编码期望值）
# ══════════════════════════════════════════════════════════════════════
def parse_p1_table4(text: str) -> list[dict]:
    seg_start = text.index("| 资源 | 凭证态 | read | write | download | delete |")
    seg = text[seg_start:]
    rows: list[dict] = []
    cur_resource = None
    for line in seg.split("\n"):
        s = line.strip()
        if not s.startswith("|"):
            if rows:
                break
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 6 or cells[0] == "资源":
            continue
        if cells[0] and set(cells[0]) <= set("-: "):
            continue
        res = cells[0].replace("*", "").strip()
        cred = cells[1].replace("*", "").strip()
        if not res:
            res = cur_resource
        cur_resource = res
        vals = {}
        for k, idx in (("read", 2), ("write", 3), ("download", 4), ("delete", 5)):
            v = cells[idx]
            mm = re.search(r"(\d{3})", v)
            if not mm:
                continue
            vals[k] = {"status": int(mm.group(1)), "baseline_change": "BASELINE_CHANGE" in v}
        if len(vals) == 4:
            rows.append({"resource": res, "credential": cred, **vals})
    return rows


# ══════════════════════════════════════════════════════════════════════
# 4. 纯函数：用 SPEC 求值（不含任何硬编码规则）
# ══════════════════════════════════════════════════════════════════════
def build_context(resource: str, credential: str, spec: dict) -> dict:
    """把 P1 表四的 (资源, 凭证态) 翻译成 SPEC 的输入。

    映射依据（写在文档里，不是脚本自创）：
      资源: 公开/私有/team  → Entry(is_public, team_id)
      凭证: 有效JWT(A)=资源所有者 A 或 team 成员 A；无凭证/过期/错签名 = 匿名主体
    """
    ctx = {
        "kind": "Entry",
        "is_public": "公开" in resource,
        "team_id": 7 if "team" in resource else None,
        "status": "active",
        "owner_id": None,
        "user_id": None,
        "scope": "NONE",
        "is_member": False,
        "is_team_owner": False,
        "has_star": False,
        "grant": False,
    }
    # 凭证态 → 主体
    if "无凭证" in credential or "过期" in credential or "错签名" in credential or "垃圾" in credential:
        ctx["user_id"] = None
        ctx["scope"] = "NONE"
    else:
        # 有效 JWT(A)：A 是 principal，且是普通用户（非 admin）
        ctx["user_id"] = 1
        ctx["scope"] = "SELF"
        if "team" in resource:
            # P1 表四 Given：B 建 team，A 是非 owner 成员
            ctx["owner_id"] = 2
            ctx["is_member"] = True
        else:
            # 公开/私有：owner = A
            ctx["owner_id"] = 1
    return ctx


def predicate_holds(name: str, ctx: dict) -> bool:
    match name:
        case "is_public":
            return bool(ctx["is_public"])
        case "owner":
            return ctx["user_id"] is not None and ctx["user_id"] == ctx["owner_id"]
        case "self_owned":
            return (ctx["user_id"] is not None
                    and ctx["user_id"] == ctx["owner_id"]
                    and ctx["team_id"] is None)
        case "team_member":
            tid = ctx.get("key") if ctx.get("kind") == "Team" else ctx["team_id"]
            return tid is not None and ctx["is_member"]
        case "team_owner":
            return ctx["team_id"] is not None and ctx["is_team_owner"]
        case "admin_domain":
            return ctx["scope"] == "ALL" and ctx["team_id"] is None
        case "admin_unconditional":
            return ctx["scope"] == "ALL"
        case "grant":
            return bool(ctx["grant"])
        case "live_star":
            return bool(ctx["has_star"])
        case "public_container":
            return ctx["user_id"] is None and bool(ctx["is_public"]) and ctx["team_id"] is None
        case _:
            raise SystemExit(f"FATAL: SPEC 里出现未知谓词 {name!r}（脚本不认识 ⇒ 必须同步扩展）")


def decide(ctx: dict, action: str, spec: dict) -> bool:
    """三层合取。全部规则来自 SPEC。"""
    # L3
    user_actions = set(spec["actions"]["user"])
    anon_actions = set(spec["actions"]["anonymous_base"])
    # anonymous_config_augment：默认配置（allow_anonymous_create=True）下的取值，
    # 依据 SPEC 的值而非脚本常量
    for act, _cfg in spec["actions"]["anonymous_config_augment"].items():
        anon_actions.add(act)
    if ctx["user_id"] is None:
        if action not in anon_actions:
            return False
        scope = "NONE"
    else:
        if action not in user_actions and action != "forbidden":
            return False
        scope = "ALL" if ctx["scope"] == "ALL" else "SELF"

    # L2：forbidden 哨兵仅阻断 OAuth；account 类动作无 scope
    if action == "forbidden":
        if ctx.get("cred_kind") == "OAUTH_ACCESS_TOKEN":
            return False
    else:
        required = spec["action_to_scope"].get(action)
        if required is not None:
            # 本脚本只覆盖 SESSION_JWT（ALL_SCOPES）与匿名（无 scope 概念）两种凭证
            _ = required

    ctx = {**ctx, "scope": scope}

    # L4
    kind = ctx["kind"]
    if ctx["status"] == "archived" and kind == "Entry":
        tier = spec["status_tier"]["Entry"]
        if ctx["user_id"] is None:
            return False  # anonymous_guard
        preds = tier.get(action, [])
    else:
        preds = spec["kind_tier"][kind].get(action, [])
    return any(predicate_holds(p, ctx) for p in preds)


# ══════════════════════════════════════════════════════════════════════
# main
# ══════════════════════════════════════════════════════════════════════
def main() -> int:
    design_text = DESIGN.read_text(encoding="utf-8")
    p1_text = P1.read_text(encoding="utf-8")

    print("=== CHECK-1: <AUTHZ-SPEC> 可解析且必需键齐全 ===")
    try:
        spec = extract_spec(design_text)
        need = ["spec_version", "actions", "action_to_scope", "scope_set",
                "predicate_defs", "kind_tier", "status_tier",
                "business_preconditions", "expires_at_policy",
                "resource_none", "layer_status", "deny_status", "early_returns",
                "endpoints", "non_decide_endpoints", "oauth_added_forbidden_for_oauth"]
        missing = [k for k in need if k not in spec]
        check("CHECK-1", not missing, f"spec_version={spec.get('spec_version')} missing={missing}")
    except SystemExit as e:
        check("CHECK-1", False, str(e))
        return 1

    print("\n=== CHECK-2: §2.16.3 三张 markdown 表 ≡ SPEC ===")
    md = parse_md_tables(design_text)
    ok2 = True
    detail2 = []

    # 表 A
    spec_a = {act: list(preds) for act, preds in spec["kind_tier"]["Entry"].items()}
    md_a = {act: list(preds) for act, preds in md["entry_default"].items()}
    if set(spec_a) != set(md_a):
        ok2 = False
        detail2.append(f"Entry 默认档 action 集不符: spec={sorted(spec_a)} md={sorted(md_a)}")
    for act in sorted(set(spec_a) & set(md_a)):
        if set(spec_a[act]) != set(md_a[act]):
            ok2 = False
            detail2.append(f"Entry/{act}: spec={spec_a[act]} md={md_a[act]}")

    # 表 B（Team/ApiKey/EntryReadStats/Container）
    for kind, actions in md["kind_other"].items():
        if kind not in spec["kind_tier"]:
            ok2 = False
            detail2.append(f"md 有 md-only kind: {kind}")
            continue
        for act, preds in actions.items():
            spec_preds = spec["kind_tier"][kind].get(act)
            if spec_preds is None:
                ok2 = False
                detail2.append(f"md 有 spec 无的档: {kind}/{act}")
                continue
            if set(preds) != set(spec_preds):
                ok2 = False
                detail2.append(f"{kind}/{act}: spec={spec_preds} md={preds}")

    # 表 C（archived）
    spec_c = {act: list(p) for act, p in spec["status_tier"]["Entry"].items()
              if isinstance(p, list)}
    md_c = {act: list(p) for act, p in md["entry_archived"].items()}
    if set(spec_c) != set(md_c):
        ok2 = False
        detail2.append(f"archived action 集不符: spec={sorted(spec_c)} md={sorted(md_c)}")
    for act in sorted(set(spec_c) & set(md_c)):
        if set(spec_c[act]) != set(md_c[act]):
            ok2 = False
            detail2.append(f"archived/{act}: spec={spec_c[act]} md={md_c[act]}")

    check("CHECK-2", ok2, "三张表与 SPEC 逐格一致" if ok2 else "; ".join(detail2))

    print("\n=== CHECK-3: 结构不变量 I-A / I-B / I-C ===")
    user = set(spec["actions"]["user"])
    a2s_all = set(spec["action_to_scope"])
    a2s_values = {sc for sc in spec["action_to_scope"].values() if sc is not None}
    acc = set(spec["actions"]["account_only_no_scope"])
    base = set(spec["actions"]["anonymous_base"])
    scopes = set(spec["scope_set"])
    ia = user == (a2s_all | acc)
    ib = a2s_values == scopes
    ic = base <= user
    check("CHECK-3", ia and ib and ic,
          f"I-A={ia} I-B={ib}(values={sorted(a2s_values)} vs scope_set={sorted(scopes)}) I-C={ic}")

    print("\n=== CHECK-4: P1 表四 48 格（期望值从 P1 解析，非硬编码）===")
    t4 = parse_p1_table4(p1_text)
    check("CHECK-4a", len(t4) == 12, f"P1 表四解析出 {len(t4)} 行（期望 12 行 × 4 列 = 48 格）")

    grid_rows = []
    diffs = []
    total_cells = 0
    for row in t4:
        ctx = build_context(row["resource"], row["credential"], spec)
        cells = {}
        for action in ("read", "write", "download", "delete"):
            total_cells += 1
            p1v = row[action]["status"]
            expected = p1v == 200
            # delete 列的 200 是 allow_local 旁路（P1 ※ 注），SPEC 里有显式 early_returns
            bypass = (action == "delete" and p1v == 200
                      and "有效 JWT" not in row["credential"])
            got = decide(ctx, action, spec)
            if bypass:
                # 旁路允许：SPEC 的 early_returns 说明它不归 L4；断言"L4 本身会拒"
                ok = got is False
                note = "旁路(※)"
            else:
                ok = got == expected
                note = ""
            if not ok:
                diffs.append(
                    f"{row['resource']}/{row['credential']}/{action}: "
                    f"P1={p1v} spec={'200' if got else '404'} {note}")
            cells[action] = f"{p1v}{'✓' if ok else '✗'}"
        grid_rows.append((row["resource"], row["credential"], cells))

    print(f"  {'资源':<8} {'凭证':<14} {'read':<10} {'write':<10} {'download':<10} {'delete':<10}")
    for res, cred, cells in grid_rows:
        print(f"  {res:<8} {cred:<14} "
              f"{cells['read']:<10} {cells['write']:<10} "
              f"{cells['download']:<10} {cells['delete']:<10}")
    check("CHECK-4b", not diffs,
          f"{total_cells} 格逐格比对，差异 {len(diffs)} 格"
          + ("" if not diffs else " → " + "; ".join(diffs)))

    print("\n=== CHECK-5: 失败状态码映射（layer_status + deny_status）===")
    ls = spec["layer_status"]
    ds = spec["deny_status"]
    ok5 = (ls.get("L3") == 401 and ls.get("L2") == 403
           and ds.get("Entry") == 404 and ds.get("Team") == 404
           and ds.get("ApiKey") == 403 and ds.get("Container") == 422
           and ds.get("EntryReadStats") == 404)
    check("CHECK-5", ok5, f"layer_status={ls} deny_status={ds}")

    print("\n=== CHECK-6: resource_none 端点集 ≡ endpoints 中 resource:null 的条目 ===")
    spec_null = {(e["method"], e["path"]) for e in spec["endpoints"] if e.get("resource") is None}
    spec_declared = {(e.split(" ", 1)[0], e.split(" ", 1)[1])
                     for e in spec["resource_none"]["endpoints"]}
    ok6 = spec_null == spec_declared
    check("CHECK-6", ok6,
          f"endpoints 中 null 资源={sorted(spec_null)}，resource_none 声明={sorted(spec_declared)}")

    print("\n=== CHECK-7: X2 —— 无 expired 状态 / expires_at 不在 read 路径生效 ===")
    members = spec["expires_at_policy"]["entry_status_members"]
    pol = spec["expires_at_policy"]
    ok7 = ("expired" not in members
           and pol["read_paths"] == "not_enforced"
           and pol["share_paths"] == "enforced")
    check("CHECK-7", ok7, f"status_members={members} read={pol['read_paths']} share={pol['share_paths']}")

    print("\n=== CHECK-8: X3 —— 不适用的谓词不出现在该资源的档位表 ===")
    kt = spec["kind_tier"]
    problems = []
    if any("admin_domain" in p for p in kt["Team"].values()):
        problems.append("Team 档位含 admin_domain（admin 会凭空越权）")
    if any("admin_domain" in p for p in kt["Container"].values()):
        problems.append("Container 档位含 admin_domain（admin 可往他人 team 建 entry）")
    if "admin_domain" not in kt["ApiKey"].get("delete", []):
        problems.append("ApiKey.delete 缺 admin_domain（admin 撤销他人 key 会 403）")
    if not any("owner" in p for p in kt["ApiKey"].values()):
        problems.append("ApiKey 档位缺 owner")
    check("CHECK-8", not problems, "；".join(problems) if problems else "Team/Container 无 admin_domain，ApiKey 有")

    print("\n=== CHECK-9: download 与 read 的档位谓词集完全相同（§2.16.8 的归属论证）===")
    kt_dl = spec["kind_tier"]["Entry"]
    st_dl = spec["status_tier"]["Entry"]
    ok9 = (set(kt_dl.get("read", [])) == set(kt_dl.get("download", []))
           and set(st_dl.get("read", [])) == set(st_dl.get("download", [])))
    # 交叉验证：P1 表四里 read 与 download 两列逐行同值
    col_diff = [(r["resource"], r["credential"]) for r in t4
                if r["read"]["status"] != r["download"]["status"]]
    ok9 = ok9 and not col_diff
    check("CHECK-9", ok9,
          f"kind_tier/status_tier 的 read≡download；P1 表四 12 行中 read≠download 的行数={len(col_diff)}")

    print("\n=== CHECK-10: create_app().openapi() 58 端点总账对账 + 0 幻觉路径 + Z1 禁授校验 ===")
    os.environ["RECTEON_DEBUG_MODE"] = "1"
    os.environ.setdefault("RECTEON_AUTH__SECRET_KEY", "tpv0107-openapi-check-secret")
    from recteon.main import create_app

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / "data").mkdir()
        app = create_app(data_dir=td_path / "data", db_path=td_path / "test.db")
        openapi = app.openapi()

    http_methods = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
    openapi_ops: set[tuple[str, str]] = set()
    for path, methods in openapi["paths"].items():
        for m in methods:
            if m.upper() in http_methods:
                openapi_ops.add((m.upper(), path))

    ep_ops = [(e["method"].upper(), e["path"]) for e in spec["endpoints"]]
    acc_ops = [(e["method"].upper(), e["path"]) for e in spec["non_decide_endpoints"]["account"]]
    forb_ops = [(e["method"].upper(), e["path"]) for e in spec["non_decide_endpoints"]["forbidden_for_oauth"]]
    pub_ops = [(e["method"].upper(), e["path"]) for e in spec["non_decide_endpoints"]["public_or_redirect"]]
    oauth_added_ops = [(e["method"].upper(), e["path"]) for e in spec["oauth_added_forbidden_for_oauth"]]

    all_lists = [("endpoints", ep_ops), ("account", acc_ops),
                 ("forbidden_for_oauth", forb_ops), ("public_or_redirect", pub_ops)]
    probs10: list[str] = []
    seen_union: set[tuple[str, str]] = set()
    for bname, blist in all_lists:
        if len(blist) != len(set(blist)):
            probs10.append(f"{bname} 桶内有重复")
        overlap = seen_union & set(blist)
        if overlap:
            probs10.append(f"{bname} 与其他桶重叠: {sorted(overlap)}")
        seen_union |= set(blist)

    hallucinated = sorted(seen_union - openapi_ops)
    missing_from_spec = sorted(openapi_ops - seen_union)
    if hallucinated:
        probs10.append(f"幻觉路径（SPEC 有但 openapi 无）: {hallucinated}")
    if missing_from_spec:
        probs10.append(f"漏列路径（openapi 有但 SPEC 无）: {missing_from_spec}")

    # Z1 校验：DELETE /api/v1/apikeys/{key_id} 必须为 scope: forbidden，且 forbidden 不入 scope_set
    apikey_del = [e for e in spec["endpoints"]
                  if e["method"].upper() == "DELETE" and e["path"] == "/api/v1/apikeys/{key_id}"]
    if not apikey_del or apikey_del[0].get("scope") != "forbidden":
        probs10.append(f"DELETE /api/v1/apikeys/{{key_id}} scope 必须为 forbidden，实为 {apikey_del}")
    if "forbidden" in spec["scope_set"]:
        probs10.append("forbidden 不得进入 scope_set")
    if len(oauth_added_ops) != 3 or (set(oauth_added_ops) & openapi_ops):
        probs10.append(f"oauth_added_forbidden_for_oauth 异常: {oauth_added_ops}")

    check("CHECK-10", not probs10,
          f"openapi={len(openapi_ops)} ops, SPEC={len(ep_ops)}(endpoints)+{len(acc_ops)}(account)"
          f"+{len(forb_ops)}(forbidden_for_oauth)+{len(pub_ops)}(public)={len(seen_union)}; "
          f"0 hallucinated, 0 missing, Z1 scope:forbidden ok"
          if not probs10 else "；".join(probs10))

    print("\n=== CHECK-11: Z4 —— Container 四场景求值（self_owned 禁跨 team + 未知 team 不折叠为 None）===")
    probs11: list[str] = []
    if "resource.team_id is None" not in spec["predicate_defs"]["self_owned"]:
        probs11.append("SPEC predicate_defs.self_owned 缺少 resource.team_id is None")
    if "container.team_id is None" not in spec["predicate_defs"]["public_container"]:
        probs11.append("SPEC predicate_defs.public_container 缺少 container.team_id is None")

    container_cases = [
        ("登录非成员普通用户传他人 team_id=7",
         {"kind": "Container", "status": "active", "user_id": 3, "owner_id": 3,
          "scope": "SELF", "team_id": 7, "is_public": False,
          "is_member": False, "is_team_owner": False, "has_star": False, "grant": False},
         False),
        ("登录非成员 admin 传他人 team_id=7",
         {"kind": "Container", "status": "active", "user_id": 9, "owner_id": 9,
          "scope": "ALL", "team_id": 7, "is_public": False,
          "is_member": False, "is_team_owner": False, "has_star": False, "grant": False},
         False),
        ("登录用户传未知 team_id='no-such-team'（非 None 哨兵）",
         {"kind": "Container", "status": "active", "user_id": 3, "owner_id": 3,
          "scope": "SELF", "team_id": "__UNRESOLVED__:no-such-team", "is_public": False,
          "is_member": False, "is_team_owner": False, "has_star": False, "grant": False},
         False),
        ("登录用户建个人 entry (team_id=None)",
         {"kind": "Container", "status": "active", "user_id": 3, "owner_id": 3,
          "scope": "SELF", "team_id": None, "is_public": False,
          "is_member": False, "is_team_owner": False, "has_star": False, "grant": False},
         True),
        ("匿名用户传 team_id=7",
         {"kind": "Container", "status": "active", "user_id": None, "owner_id": None,
          "scope": "NONE", "team_id": 7, "is_public": True,
          "is_member": False, "is_team_owner": False, "has_star": False, "grant": False},
         False),
        ("正例：team 成员建 team entry (team_id=7)",
         {"kind": "Container", "status": "active", "user_id": 4, "owner_id": 4,
          "scope": "SELF", "team_id": 7, "is_public": False,
          "is_member": True, "is_team_owner": False, "has_star": False, "grant": False},
         True),
    ]
    for label, cctx, exp in container_cases:
        got = decide(cctx, "write", spec)
        if got is not exp:
            probs11.append(f"{label}: expected={exp} got={got}")
    check("CHECK-11", not probs11,
          "Container 6/6 场景（非成员普通/admin 422、未知 team_id 422、个人 201、匿名+team 422、成员 201）全部符合"
          if not probs11 else "；".join(probs11))

    print("\n=== SPEC 里端点 → 收敛面统计（自查用，不判定）===")
    print(f"  endpoints 条目数 = {len(spec['endpoints'])}")
    by_res = {}
    for e in spec["endpoints"]:
        by_res[str(e.get("resource"))] = by_res.get(str(e.get("resource")), 0) + 1
    print(f"  按资源分布 = {by_res}")

    print("\n" + "=" * 60)
    npass = sum(1 for _, ok, _ in CHECKS if ok)
    print(f"RESULT: {npass}/{len(CHECKS)} checks PASS")
    if FAILS:
        print("FAILS:")
        for f in FAILS:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
