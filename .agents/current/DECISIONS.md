# Decisions

- [G1/T003] 全站 Cookie 强制 `__Host-` + `Secure; HttpOnly; SameSite=Lax; Path=/`；httpx 测试须用 `base_url="https://test"`。
- [G1/T015] `main.py` 全局 API key 中间件仅放行白名单路径，新增免认证短链（如 `/{slug}.md`）须同步加入豁免。
- [G1/T019] 新增任何 `Path.home()` 模块级常量时，须在 `backend/tests/conftest.py::isolate_user_home` 逐模块重绑并登记 `test_home_isolation.py`。
- [G1/T020] `auto-pr.yml` 合并后通过 `gh workflow run ci.yml --repo ... --ref main` 强制补跑 `main` CI，并校验 `jobs > 0`。
- [G1/T021] `backend/pyproject.toml` 固定 `opentelemetry-api>=1.44.0,<1.46.0`（FastAPI 位置参数兼容守卫）。
- [Forge-v0.1.1] 协议与门禁已升级至 `agateon/forge@v0.1.1`，`.agents/config.json` 已配置 `hygiene.ignore_globs: ["scripts/seed-data/**/*.md"]`，G1 完整过程产物归档于 `.agents/archive/G1/`，当前锁态为 `halted`（`fencing_token: 55`）。
