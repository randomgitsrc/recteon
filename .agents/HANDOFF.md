# HANDOFF.md

## 1. 进度摘要
- **最新切片**：`AgentD_dsh`（epoch `49`）修复 **`T019`**（测试 HOME 隔离缺陷），登记 **`T020`**（`main` CI 缺口）为 `TODO`。- **T019 根因**：`auth.SECRET_KEY_FILE` 导入期绑定 `Path.home()/".recteon"/".secret_key"`，而 `conftest.py` 只隔离 `CONFIG_FILE`/`RECTEON_STORAGE__*`，**从未隔离 HOME**。15 个密钥落盘用例真实写入 `~/.recteon/`（违反铁律 3），只读 HOME 下报 `OSError: [Errno 30]`，曾被误判为沙盒假失败。
- **T019 修复**：conftest 加 session 级 `isolate_user_home`（`setenv HOME` 覆盖惰性 `Path.home()` + 重绑 `auth`/`admin_service` 导入期常量），加 `tests/test_home_isolation.py` 4 条 BDD 守护。
- **验证**：`pytest tests/ -q` 在**真实 HOME** 下 exit 0（不再靠 `HOME=/tmp` 绕行）；`-n auto` 亦 exit 0；`ruff` 全绿。
## 2. 下一步
- **`T019` → `IN_REVIEW`**：改了 `conftest.py` 与新增测试，须下轮独立复核（重点：HOME 重定向是否造成假通过）。
- **`T020`**：`GITHUB_TOKEN` 合并抑制 `main` push，合流后 `main` 零 CI，最近结论仍为 12-03 `failure`。
