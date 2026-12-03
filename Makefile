# Recteon 项目根级 Makefile
# 统一前后端构建和发布

# Use bash so `set -o pipefail` works (sh/dash rejects it)
SHELL := /bin/bash

# Tokens are resolved at publish time from env vars or ~/.bash_env / ~/.recteon/.release-env
# Do NOT pre-read with ?= — empty string counts as "set" and blocks the fallback

# === Progress visibility (T080 followup) ===
# All tee/tail commands write logs here. Override: make LOG_DIR=/path/to/logs <target>
LOG_DIR ?= /tmp/recteon-bg
$(shell mkdir -p $(LOG_DIR))

.PHONY: help ship build build-frontend build-backend build-fast test test-quick test-failed test-frontend test-backend lint lint-fix typecheck guard-venv publish clean install dev debug debug-quick debug-build debug-start debug-stop debug-seed debug-restart debug-test debug-verify-isolation debug-test-mcp debug-status verify-local pre-publish pre-publish-quick bump-version bump-mcp-version sync-version-docs doc-checklist check-docs check-env-vars doc-audit setup-hooks build-mcp test-mcp-unit test-mcp pre-publish-npm publish-npm publish-npm-dry bg-clean

# Default target
help:
	@echo "Recteon Build System"
	@echo ""
	@echo "DEVELOPMENT:"
	@echo "  make build          - Build both frontend and backend (clean build)"
	@echo "  make build-fast     - Incremental build (faster, uses cache)"
	@echo "  make test           - Run all tests"
	@echo "  make test-quick     - Run tests without rebuilding (auto-checks venv)"
	@echo "  make lint           - Run ruff code linting"
	@echo "  make lint-fix       - Auto-fix lint issues"
	@echo "  make typecheck      - Run vue-tsc type checking"
	@echo "  make verify-local   - Quick local verification (build-fast + test-quick)"
	@echo "  make dev            - Install in editable mode for development"
	@echo "  make clean          - Clean all build artifacts"
	@echo ""
	@echo "DEBUG (before release, see docs/process/debug-workflow.md):"
	@echo "  make debug          - Full debug: build + start + E2E test"
	@echo "  make debug-quick    - Quick debug: build-fast + start + seed (no E2E, ~20s)"
	@echo "  make debug-build    - Build and verify static files"
	@echo "  make debug-start    - Start dev server on port 8888"
	@echo "  make debug-stop     - Stop dev server"
	@echo "  make debug-test     - Run E2E tests"
	@echo "  make debug-status   - Check dev server status"
	@echo ""
	@echo "RELEASE（推荐：一个入口 make ship）:"
	@echo "  1. make ship DRY=1  - 看哪个产品有改动、会发哪个渠道（不执行）"
	@echo "  2. make ship        - 自动 bump 有改动的产品，并打印后续步骤"
	@echo "  3. 填 CHANGELOG.md，然后："
	@echo "       git add CHANGELOG.md && git commit --amend --no-edit"
	@echo "       git tag -f vx.y.z HEAD      # amend 后必须重指（DEBT0021）"
	@echo "  4. git push && git push --tags   - CI 自动发布到 PyPI / npm"
	@echo ""
	@echo "  两个产品：recteon → PyPI（tag v*）；@recteon/mcp-server → npm（tag mcp-v*）"
	@echo ""
	@echo "  兜底（仅 CI 不可用时，正常不要用）:"
	@echo "    make publish      - 本地 build + twine 上传 PyPI"
	@echo "    make publish-npm  - 本地 npm publish"
	@echo ""
	@echo "DOCUMENTATION:"
	@echo "  make doc-checklist      - 查看当前变更需要更新哪些文档"
	@echo "  make sync-version-docs  - 仅同步文档版本号（不 bump）"
	@echo "  make check-doc-sync     - 全面文档一致性检查"
	@echo "  make update-docs        - 自动生成 FEATURES.md"
	@echo "  make setup-local        - 初始化本地配置 (.claude/.opencode agents symlink)"
	@echo "  make setup-hooks        - 安装 pre-commit hook"
	@echo ""
	@echo "MCP SERVER:"
	@echo "  make build-mcp          - Build MCP Server"
	@echo "  make test-mcp-unit      - Run MCP unit tests"
	@echo "  make test-mcp           - Run MCP unit tests (integration/e2e separated)"
	@echo "  make publish-npm-dry    - Dry-run npm publish"
	@echo "  make publish-npm        - Publish MCP Server to npm"
	@echo "  make bump-mcp-version NEW_MCP_VERSION=x.y.z - Bump MCP version independently"
	@echo ""
	@echo "Full docs: docs/process/debug-workflow.md docs/process/release.md"

# =============================================================================
# Build Targets
# =============================================================================

# Full build: ensures static files are fresh before backend packaging
build: clean build-frontend build-backend
	@echo "✓ Build complete"

# Fast build: skip clean, use npm cache (for development iterations)
build-fast: build-frontend-fast build-backend-fast
	@echo "✓ Fast build complete"

# Build frontend (full)
build-frontend:
	@echo "→ [1/2] npm ci (~2-3 min)..."
	@set -o pipefail; \
	mkdir -p $(LOG_DIR); \
	LOG=$(LOG_DIR)/build-frontend.log; \
	cd frontend-v3 && npm ci --no-audit --no-fund 2>&1 | tee $$LOG | tail -5 \
		|| { echo "✗ npm ci failed, last 30 lines of log:"; tail -30 $$LOG; exit 1; }
	@echo "→ [2/2] vite build (~10s)..."
	@set -o pipefail; \
	cd frontend-v3 && npm run build 2>&1 | tee -a $(LOG_DIR)/build-frontend.log | tail -10 \
		|| { echo "✗ vite build failed, last 30 lines of log:"; tail -30 $(LOG_DIR)/build-frontend.log; exit 1; }
	@echo "  ✓ $$(ls frontend-v3/dist/assets/ 2>/dev/null | wc -l) static files"
	@echo "→ Copying static files to backend..."
	rm -rf backend/recteon/static/*
	cp -r frontend-v3/dist/* backend/recteon/static/
	@echo "→ Verifying static files copied correctly..."
	@DIST_COUNT=$$(ls frontend-v3/dist/ | wc -l) && \
	STATIC_COUNT=$$(ls backend/recteon/static/ 2>/dev/null | wc -l) && \
	if [ "$$DIST_COUNT" -ne "$$STATIC_COUNT" ]; then \
		echo "✗ Error: File count mismatch (dist: $$DIST_COUNT, static: $$STATIC_COUNT)"; \
		exit 1; \
	fi && \
	echo "✓ Frontend built and copied ($$STATIC_COUNT files)"

# Build frontend (fast) - skip npm ci if node_modules exists
build-frontend-fast:
	@if [ ! -d "frontend-v3/node_modules" ]; then \
		echo "→ Installing dependencies..."; \
		cd frontend-v3 && npm ci; \
	else \
		echo "→ Using existing node_modules"; \
	fi
	@echo "→ vite build (cached, ~10s)..."
	@set -o pipefail; \
	mkdir -p $(LOG_DIR); \
	cd frontend-v3 && npm run build 2>&1 | tee $(LOG_DIR)/build-frontend-fast.log | tail -5 \
		|| { echo "✗ vite build failed, last 30 lines:"; tail -30 $(LOG_DIR)/build-frontend-fast.log; exit 1; }
	@echo "  ✓ $$(ls frontend-v3/dist/assets/ 2>/dev/null | wc -l) static files"
	@echo "→ Copying static files to backend..."
	rm -rf backend/recteon/static/*
	cp -r frontend-v3/dist/* backend/recteon/static/
	@echo "✓ Frontend built and copied"

# Build backend wheel (full)
build-backend:
	@echo "→ Cleaning build artifacts..."
	cd backend && rm -rf dist *.egg-info .pytest_cache build
	find backend -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find backend -type f -name "*.pyc" -delete
	@echo "→ Building backend wheel (~5-10s)..."
	@cd backend && /usr/bin/python3 -m build --wheel --verbose 2>&1 | tee $(LOG_DIR)/build-backend.log | tail -5 \
		|| { echo "✗ build failed, last 30 lines of log:"; tail -30 $(LOG_DIR)/build-backend.log; exit 1; }
	@echo "✓ Backend wheel built"

# Build backend wheel (fast) - minimal cleanup
build-backend-fast:
	@echo "→ Building backend wheel (fast, ~5s)..."
	@cd backend && rm -rf dist *.egg-info build
	@set -o pipefail; \
	cd backend && /usr/bin/python3 -m build --wheel 2>&1 | tee $(LOG_DIR)/build-backend-fast.log | tail -5 \
		|| { echo "✗ build failed, last 30 lines of log:"; tail -30 $(LOG_DIR)/build-backend-fast.log; exit 1; }
	@echo "✓ Backend wheel built"

# =============================================================================
# Test Targets
# =============================================================================

# Guard: ensure venv exists and has core dependencies (T060 lesson)
guard-venv:
	@if [ ! -d "backend/.venv" ]; then \
		echo "⚠️  venv 不存在，请先运行 make dev"; exit 1; \
	fi
	@cd backend && .venv/bin/python -c "import recteon" 2>/dev/null || \
		(echo "⚠️  recteon 不可导入，请运行 make dev"; exit 1)
	@cd backend && .venv/bin/python -c "import pytest, httpx" 2>/dev/null || \
		(echo "⚠️  测试依赖缺失，请运行 make dev"; exit 1)

# Run all tests (rebuild first)
test: build-backend test-backend test-frontend
	@echo "✓ All tests passed"

# Quick test - run tests without rebuilding
test-quick: guard-venv
	@echo "→ Running backend tests (~30-60s with xdist, 1068 tests)..."
	cd backend && .venv/bin/python -m pytest tests/ -n auto --tb=short
	@echo "✓ Tests passed"

# Run only failed tests (no guard-venv: if tests ran before, venv is fine)
test-failed:
	@echo "→ Running only failed tests..."
	cd backend && .venv/bin/python -m pytest tests/ --lf -v --tb=short

test-frontend:
	@if [ ! -d "frontend-v3/node_modules" ]; then \
		echo "→ Installing frontend dependencies..."; cd frontend-v3 && npm ci; \
	fi
	@echo "→ Running frontend tests (~30-60s)..."
	cd frontend-v3 && npx vitest run

test-backend: guard-venv
	@echo "→ Running backend tests..."
	cd backend && .venv/bin/python -m pytest tests/ -v --tb=short

# Lint and type checking
lint: guard-venv
	@echo "→ Running ruff check..."
	cd backend && .venv/bin/ruff check recteon/ tests/

lint-fix: guard-venv
	@echo "→ Running ruff check --fix + format..."
	cd backend && .venv/bin/ruff check --fix recteon/ tests/ && .venv/bin/ruff format recteon/ tests/

typecheck:
	@echo "→ Running vue-tsc type check (~30-60s)..."
	@set -o pipefail; \
	mkdir -p $(LOG_DIR); \
	cd frontend-v3 && npx vue-tsc --noEmit 2>&1 | tee $(LOG_DIR)/typecheck.log | tail -10 \
		|| { echo "✗ type check failed, last 30 lines:"; tail -30 $(LOG_DIR)/typecheck.log; exit 1; }
	@echo "  ✓ type check passed"

# =============================================================================
# Verification Targets
# =============================================================================

# Quick local verification (fast build + quick test)
verify-local: build-fast test-quick check-version check-changelog
	@echo ""
	@echo "✓ Local verification passed"
	@echo "  - Build: OK"
	@echo "  - Tests: OK"
	@echo "  - Version: OK"
	@echo ""
	@echo "Next steps:"
	@echo "  make debug          - Run full debug with E2E tests"
	@echo "  make pre-publish    - Full pre-publish check"

# Version consistency check: verify all source+doc files match VERSIONS.json
check-version:
	@echo "→ Checking version consistency..."
	@python3 scripts/sync_versions.py --check

# Check changelog is updated
check-changelog:
	@echo "→ Checking CHANGELOG..."
	@RECTEON_VER=$$(python3 -c "import json; print(json.load(open('VERSIONS.json'))['recteon'])"); \
	MCP_VER=$$(python3 -c "import json; print(json.load(open('VERSIONS.json'))['mcp_server'])"); \
	if ! grep -q "## \[$$RECTEON_VER\]" CHANGELOG.md; then \
		echo "✗ Error: Version $$RECTEON_VER not found in CHANGELOG.md"; \
		exit 1; \
	fi; \
	if ! grep -q "## \[mcp-v$$MCP_VER\]" CHANGELOG.md; then \
		echo "✗ Error: MCP Version $$MCP_VER not found in CHANGELOG.md"; \
		exit 1; \
	fi; \
	echo "✓ CHANGELOG.md contains recteon v$$RECTEON_VER and mcp v$$MCP_VER"

# Verify wheel contains correct static files
verify-wheel:
	@echo "→ Verifying wheel contents..."
	@cd backend && python3 scripts/verify_wheel.py

bg-clean:
	@echo "→ Cleaning bg logs older than 7 days..."
	@find $(LOG_DIR) -name '*.log' -mtime +7 -delete 2>/dev/null || true
	@echo "  ✓ Done"
# =============================================================================
# Release Targets
# =============================================================================

# Bump version: edit VERSIONS.json → sync all files → commit + tag
bump-version:
	@if [ -z "$(NEW_VERSION)" ]; then \
		echo "Usage: make bump-version NEW_VERSION=x.y.z"; \
		echo "Example: make bump-version NEW_VERSION=0.1.56"; \
		exit 1; \
	fi
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "→ Step 1/5: Bump recteon → VERSIONS.json + 同步所有源码和文档..."
	@python3 scripts/sync_versions.py --bump-recteon $(NEW_VERSION)
	@echo "→ Step 2/5: 验证同步结果..."
	@python3 scripts/sync_versions.py --check || (echo "  ✗ 同步验证失败"; exit 1)
	@echo "→ Step 3/5: 构建前端并更新静态文件..."
	@make build-frontend-fast > $(LOG_DIR)/bump-build.log 2>&1 && echo "  ✓ 前端构建成功" || (echo "  ✗ 前端构建失败，查看 $(LOG_DIR)/bump-build.log"; exit 1)
	@echo "→ Step 4/5: 提交版本和静态文件..."
	@git add -A
	@git commit -m "chore(release): bump to v$(NEW_VERSION)" --quiet
	@echo "  ✓ 已提交版本和静态文件"
	@echo "→ Step 5/5: 创建 tag v$(NEW_VERSION)..."
	@git tag "v$(NEW_VERSION)"
	@echo "  ✓ 已创建 tag"
	@echo ""
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "✅ bump-version 完成: v$(NEW_VERSION)"
	@echo ""
	@echo "⚠️  重要：还需手动完成以下步骤："
	@echo ""
	@echo "  1. 编辑 CHANGELOG.md，填写 [$(NEW_VERSION)] 具体变更内容"
	@echo "     (参考: git log v$$(git describe --tags --abbrev=0 HEAD~1 2>/dev/null || echo "上一个tag")..HEAD --oneline)"
	@echo ""
	@echo "  2. 更新 CHANGELOG 后执行（⚠️ amend 后 tag 必须重指，见下）："
	@echo "     git add CHANGELOG.md && git commit --amend --no-edit"
	@echo "     git tag -f v$(NEW_VERSION) HEAD    # ← 必须！amend 会让 tag 停在旧提交"
	@echo ""
	@echo "     理由：Step 5 的 tag 指向 amend **之前**的提交；amend 后 HEAD 变了而 tag 没变，"
	@echo "           直接 push 会让远端 tag 永久缺少 amend 补入的内容（DEBT0021）。"
	@echo "     校验：git rev-parse v$(NEW_VERSION) == git rev-parse HEAD"
	@echo ""
	@echo "  3. 推送代码与 tag，由 GitHub Deployments 自动发布："
	@echo "     git push && git push origin v$(NEW_VERSION)"
	@echo "     （应急兜底才用：make publish FORCE_LOCAL_PUBLISH=1）"
	@echo ""
	@echo "  4. 查看整体流程：docs/process/release.md（含两条发布路径对比、工具链说明）"
	@echo ""
	@echo "⚠️  MCP Server 版本独立管理，如需更新请单独执行："
	@echo "     make bump-mcp-version NEW_MCP_VERSION=x.y.z"
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# Bump MCP Server version: edit VERSIONS.json → sync all files → rebuild → commit + tag
bump-mcp-version:
	@if [ -z "$(NEW_MCP_VERSION)" ]; then \
		echo "Usage: make bump-mcp-version NEW_MCP_VERSION=x.y.z"; \
		echo "Example: make bump-mcp-version NEW_MCP_VERSION=0.8.5"; \
		exit 1; \
	fi
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "→ Step 1/6: Bump mcp_server → VERSIONS.json + 同步所有源码和文档..."
	@python3 scripts/sync_versions.py --bump-mcp $(NEW_MCP_VERSION)
	@echo "→ Step 2/6: 验证同步结果..."
	@python3 scripts/sync_versions.py --check || (echo "  ✗ 同步验证失败"; exit 1)
	@echo "→ Step 3/6: 同步 lock file 版本元数据..."
	cd packages/mcp-server && npm install --package-lock-only
	@echo "→ Step 4/6: 构建 MCP dist..."
	cd packages/mcp-server && npm run build
	@echo "→ Step 5/6: 验证 package.json 版本..."
	@MCP_VERSION=$$(grep '"version":' packages/mcp-server/package.json | head -1 | sed 's/.*"version": "\(.*\)".*/\1/'); \
	if [ "$$MCP_VERSION" = "$(NEW_MCP_VERSION)" ]; then \
		echo "  ✓ package.json: v$(NEW_MCP_VERSION)"; \
	else \
		echo "  ✗ package.json version mismatch: $$MCP_VERSION"; exit 1; \
	fi
	@echo "→ Step 6/6: 提交..."
	git add -A && git commit -m "chore(mcp): bump to v$(NEW_MCP_VERSION)" --quiet && echo "  ✓ 已提交"
	git tag "mcp-v$(NEW_MCP_VERSION)" && echo "  ✓ 已创建 tag mcp-v$(NEW_MCP_VERSION)"
	@echo ""
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "✅ bump-mcp-version 完成: v$(NEW_MCP_VERSION)"
	@echo ""
	@echo "还需手动完成："
	@echo "  1. 编辑 CHANGELOG.md，填写 [mcp-v$(NEW_MCP_VERSION)] 变更内容"
	@echo "  2. git add CHANGELOG.md && git commit --amend --no-edit"
	@echo "  3. git push && git push origin mcp-v$(NEW_MCP_VERSION)"
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# 一键发布（包含完整流程，需设置 CHANGELOG）
# ══════════════════════════════════════════════════════════════════════════
# ship — 统一发布入口：按"改动了哪个产品"决定发哪个渠道（CI 负责实际上传）
#
#   make ship              # 自动检测：只动 recteon → PyPI；只动 mcp → npm；两者都动 → 都发
#   make ship BUMP=minor   # 指定 bump 类型（默认 patch；也可 major/minor）
#   make ship DRY=1        # 只检测并打印计划，不执行
#
# 判定方式：自上一个 v* tag（recteon）与上一个 mcp-v* tag（mcp）以来，
#   各自的产品目录是否有改动。两个产品版本独立，故各自判断。
# ══════════════════════════════════════════════════════════════════════════
ship:
	@set -e; \
	LAST_PV=$$(git describe --tags --abbrev=0 --match 'v[0-9]*' 2>/dev/null || echo ''); \
	LAST_MCP=$$(git describe --tags --abbrev=0 --match 'mcp-v*' 2>/dev/null || echo ''); \
	# 兜底：若最近可达 mcp tag 的版本低于 package.json 当前版本（例如 tag 被 rebase\
	# 掉成悬空），改用「package.json 版本的 bump 提交」作基线，避免把已发布改动误算成未发布。\
	# （2026-11-26 已把 mcp-v0.11.0/0.12.0 重指回链上的 bump 提交，此分支现为防御性保留）\
	PKG_VER=$$(node -p "require('./packages/mcp-server/package.json').version" 2>/dev/null || echo ''); \
	if [ -n "$$PKG_VER" ] && [ -n "$$LAST_MCP" ]; then \
		TAG_VER=$${LAST_MCP#mcp-v}; \
		if [ "$$TAG_VER" != "$$PKG_VER" ]; then \
			BASE=$$(git log --format='%H' -1 --grep="^chore(mcp): bump to v$$PKG_VER$$" 2>/dev/null || echo ''); \
			if [ -n "$$BASE" ] && git merge-base --is-ancestor $$BASE HEAD 2>/dev/null; then \
				LAST_MCP=$$BASE; \
				echo "  ℹ️  mcp-v$$TAG_VER 为悬空 tag，改用 v$$PKG_VER 的 bump 提交 $$(echo $$BASE | cut -c1-8) 作基线"; \
			fi; \
		fi; \
	fi; \
	RC_CHANGED=0; MCP_CHANGED=0; \
	if [ -n "$$LAST_PV" ]; then \
		git diff --quiet $$LAST_PV..HEAD -- backend/ frontend-v3/ scripts/seed-data/ VERSIONS.json 2>/dev/null || RC_CHANGED=1; \
	else RC_CHANGED=1; fi; \
	if [ -n "$$LAST_MCP" ]; then \
		git diff --quiet $$LAST_MCP..HEAD -- packages/mcp-server/ 2>/dev/null || MCP_CHANGED=1; \
	else MCP_CHANGED=1; fi; \
	echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"; \
	echo "🚀 ship — 按改动自动选择发布渠道"; \
	echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"; \
	echo "  recteon  上一个 tag: $${LAST_PV:-（无）}  → $$([ $$RC_CHANGED = 1 ] && echo '有改动，需发布' || echo '无改动，跳过')"; \
	echo "  mcp-server 上一个 tag: $${LAST_MCP:-（无）} → $$([ $$MCP_CHANGED = 1 ] && echo '有改动，需发布' || echo '无改动，跳过')"; \
	echo ""; \
	if [ $$RC_CHANGED = 0 ] && [ $$MCP_CHANGED = 0 ]; then \
		echo "两个产品自上次 tag 以来均无改动，无需发布。"; exit 0; \
	fi; \
	if [ -n "$(DRY)" ]; then \
		echo "[DRY] 将执行："; \
		[ $$RC_CHANGED = 1 ] && echo "  · bump-version → push v 格式 tag → CI publish.yml → PyPI"; \
		[ $$MCP_CHANGED = 1 ] && echo "  · bump-mcp-version → push mcp-v 格式 tag → CI publish-npm.yml → npm"; \
		exit 0; \
	fi; \
	if [ $$RC_CHANGED = 1 ]; then \
		echo "→ [recteon] 当前版本 $$(python3 -c "import json;print(json.load(open('VERSIONS.json'))['recteon'])")，请给出新版本："; \
		printf "  NEW_VERSION: "; read RC_NEW; \
		[ -n "$$RC_NEW" ] || { echo "  ✗ 未提供版本号，中止"; exit 1; }; \
		make bump-version NEW_VERSION=$$RC_NEW; \
	fi; \
	if [ $$MCP_CHANGED = 1 ]; then \
		echo "→ [mcp-server] 当前版本 $$(python3 -c "import json;print(json.load(open('VERSIONS.json'))['mcp_server'])")，请给出新版本："; \
		printf "  NEW_MCP_VERSION: "; read MCP_NEW; \
		[ -n "$$MCP_NEW" ] || { echo "  ✗ 未提供版本号，中止"; exit 1; }; \
		make bump-mcp-version NEW_MCP_VERSION=$$MCP_NEW; \
	fi; \
	echo ""; \
	echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"; \
	echo "✅ 版本已 bump。后续步骤（人工）："; \
	echo "  1. 填写 CHANGELOG.md 各自的版本节"; \
	echo "  2. git add CHANGELOG.md && git commit --amend --no-edit"; \
	[ $$RC_CHANGED = 1 ] && echo "  3. git tag -f v$$RC_NEW HEAD      # amend 后必须重指（DEBT0021）"; \
	[ $$MCP_CHANGED = 1 ] && echo "  4. git tag -f mcp-v$$MCP_NEW HEAD"; \
	echo "  5. git push && git push --tags    # CI 自动发布到对应渠道"; \
	echo ""; \
	echo "  ⚠️ 不要再跑 make publish / make publish-npm——CI 会做，重复会因版本已存在而失败。"; \
	echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

release:
	@if [ -z "$(NEW_VERSION)" ]; then \
		echo "Usage: make release NEW_VERSION=x.y.z"; \
		echo "Example: make release NEW_VERSION=0.1.32"; \
		exit 1; \
	fi
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "🚀 Recteon 一键发布流程"
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo ""
	@echo "此命令将执行："
	@echo "  1. bump-version (版本号 + 构建 + 提交 + tag)"
	@echo "  2. 等待你编辑 CHANGELOG"
	@echo "  3. pre-publish-quick (快速验证)"
	@echo "  4. publish (发布到 PyPI)"
	@echo "  5. push (推送到 GitHub)"
	@echo ""
	@read -p "确定要继续? [y/N] " confirm && [ "$$confirm" = "y" ] || exit 1
	@echo ""
	@echo "→ Step 1/5: bump-version..."
	@make bump-version NEW_VERSION=$(NEW_VERSION)
	@echo ""
	@echo "→ Step 2/5: 请编辑 CHANGELOG.md..."
	@echo "   建议命令: git log v$$(git describe --tags --abbrev=0 HEAD~1 2>/dev/null || echo "上一个tag")..HEAD --oneline"
	@read -p "   编辑完成后按 Enter 继续..."
	@echo ""
	@echo "→ Step 3/5: 提交 CHANGELOG 更新..."
	@git add CHANGELOG.md && git commit --amend --no-edit
	@echo "   ✓ CHANGELOG 已提交"
	@echo ""
	@echo "→ Step 4/5: 运行预发布检查..."
	@make pre-publish-quick
	@echo ""
	@echo "→ Step 5/5: 发布到 PyPI..."
	@make publish
	@echo ""
	@echo "→ 推送到 GitHub..."
	@git push && git push origin v$(NEW_VERSION)
	@echo ""
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
	@echo "✅ 发布完成: v$(NEW_VERSION)"
	@echo ""
	@echo "PyPI: https://pypi.org/project/recteon/$(NEW_VERSION)/"
	@echo "GitHub: https://github.com/randomgitsrc/recteon/releases/tag/v$(NEW_VERSION)"
	@echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# 单独同步文档版本（不 bump，用于修复漏掉的文档同步）
sync-version-docs:
	@echo "→ 同步所有版本引用..."
	@python3 scripts/sync_versions.py
	@echo ""
	@echo "提示：如需将更改加入暂存区："
	@echo "  git add README.md AGENTS.md INDEX.md CHANGELOG.md docs/roadmap/improvement-backlog.md"

# 查看当前变更需要更新哪些文档
doc-checklist:
	@python3 scripts/doc-sync/doc_checklist.py
	@echo "  3. make verify-local  - Quick verification"
	@echo "  4. git add -A && git commit -m \"chore(release): bump version to $(NEW_VERSION)\""

# Quick pre-publish check (no rebuild) - use after code fixes
pre-publish-quick: dev check-version check-changelog test-quick verify-wheel
	@echo "→ [1/5] dev (venv check) ~1-3 min..."
	@echo "→ [2/5] check-version ~1s..."
	@echo "→ [3/5] check-changelog ~1s..."
	@echo "→ [4/5] test-quick (~30-60s with xdist)..."
	@echo "→ [5/5] verify-wheel (~5s)..."
	@echo ""
	@echo "✓ Quick pre-publish checks passed"
	@echo "  Use this after code fixes to avoid full rebuild"
	@echo ""
	@echo "Ready to publish with: make publish"

# Full pre-publish check (clean build + test) - use for final verification
pre-publish: clean build dev check-version check-changelog test verify-wheel
	@echo "→ clean + build + dev + check-version + check-changelog + test + verify-wheel (~5-10 min)..."
	@echo ""
	@echo "✓ Full pre-publish checks passed"
	@echo "  - Clean build: OK"
	@echo "  - All tests: OK"
	@echo "  - Version: OK"
	@echo "  - Wheel: OK"
	@echo ""
	@echo "Ready to publish with: make publish"

# Publish pipeline: 每次重建 static+wheel（build-fast）→ 校验版本一致 → 只上传该版本 wheel
publish:
	@if [ "$(FORCE_LOCAL_PUBLISH)" != "1" ]; then \
		echo ""; \
		echo "✗ 已禁用默认本地发布，避免与 GitHub Deployments (publish.yml) 重复发布同名版本冲突。"; \
		echo "  标准发布流程：make ship → 填 CHANGELOG.md → git tag -f → git push && git push --tags"; \
		echo "  仅在 CI 不可用需紧急兜底时执行：make publish FORCE_LOCAL_PUBLISH=1"; \
		echo ""; \
		exit 1; \
	fi
	@echo ""
	@echo "⚠️  你正在走【应急本地发布】路径（FORCE_LOCAL_PUBLISH=1，跳过 CI）。"
	@echo "    正常流程请用：make ship  →  填 CHANGELOG  →  git tag -f  →  git push --tags"
	@echo "    CI 会自动上传；本命令仅用于 CI 不可用时的兜底。"
	@echo "    继续本地发布会在 push tag 时导致 CI 重复发布失败（PyPI 不接受重名版本）。"
	@echo ""
	@echo "→ Step 1/4: 检查静态文件是否已构建..."
	@if [ ! -f "backend/recteon/static/index.html" ]; then \
		echo ""; \
		echo "✗ 错误: 静态文件未构建 (backend/recteon/static/index.html 不存在)"; \
		echo ""; \
		echo "解决方案:"; \
		echo "  1. 运行 make build 构建前端并复制到 static/"; \
		echo ""; \
		exit 1; \
	fi
	@echo "  ✓ 静态文件已构建"
	@echo "→ Step 2/4: 重建 static + wheel（build-fast：前端 static 与后端 wheel 均按当前源码/版本重建）..."
	@$(MAKE) build-fast
	@echo "→ Step 3/4: 运行最终检查..."
	@$(MAKE) check-version check-changelog verify-wheel
	@VER=$$(python3 -c "import json;print(json.load(open('VERSIONS.json'))['recteon'])"); \
	WHEEL="backend/dist/recteon-$$VER-py3-none-any.whl"; \
	if [ ! -f "$$WHEEL" ]; then \
		echo "✗ Error: 待发布 wheel 不存在: $$WHEEL"; exit 1; \
	fi; \
	N=$$(ls backend/dist/*.whl 2>/dev/null | wc -l); \
	if [ "$$N" != "1" ]; then \
		echo "✗ Error: backend/dist/ 有 $$N 个 wheel（应恰好 1 个当前版本）:"; \
		ls backend/dist/*.whl; \
		echo "  解决：make build-backend（清理 dist 并按当前版本重建）"; \
		exit 1; \
	fi; \
	echo "  ✓ wheel 就绪: $$WHEEL"
	@echo "→ Step 4/4: 发布到 PyPI (filtering ANSI escape codes)..."
	@set -o pipefail; \
	VER=$$(python3 -c "import json;print(json.load(open('VERSIONS.json'))['recteon'])"); \
	WHEEL="dist/recteon-$$VER-py3-none-any.whl"; \
	TOKEN="$$PYPI_API_TOKEN"; \
	if [ -z "$$TOKEN" ]; then \
		for f in "$$HOME/.env" "$$HOME/.bash_env" "$$HOME/.recteon/.release-env"; do \
			if [ -f "$$f" ]; then \
				TOKEN=$$(bash -c 'set -a && source "$$1" 2>/dev/null && echo $$PYPI_API_TOKEN' _ "$$f"); \
				[ -n "$$TOKEN" ] && break; \
			fi; \
		done; \
	fi; \
	if [ -z "$$TOKEN" ]; then \
		echo "✗ Error: PYPI_API_TOKEN not set"; \
		echo ""; \
		echo "  获取方式：https://pypi.org/manage/account/token/"; \
		echo "  配置方式：echo 'PYPI_API_TOKEN=\"pypi-...\"' >> ~/.env"; \
		echo ""; \
		exit 1; \
	fi; \
	# 注意：以下仅适用于 publish 的 twine upload（用 \r 覆盖同一行做进度条）。 \
	# sed 删 ANSI 码并将 \r 转 \n，让进度数字可见。不适用于其他命令。 \
	cd backend && { pipx run twine upload "$$WHEEL" \
		-u __token__ -p "$$TOKEN" --non-interactive 2>&1 \
		| sed 's/\x1b\[[0-9;]*[a-zA-Z]//g; s/\r/\n/g' ; } \
		|| { \
			echo ""; \
			echo "✗ 上传失败。常见原因与解法（详见 docs/process/release.md 「5.4 发布工具链」）："; \
			echo "  1. pipx 启动即 OSError errno 30（~/.local/state 只读，仅 workspace-write 沙箱会发生）"; \
			echo "     → 用可写 state 根重跑：PIPX_HOME=\"\$$(mktemp -d)\" make publish"; \
			echo "  2. InvalidDistribution: '2.x' is not a valid metadata version → twine 需 ≥7（pipx run 会自动取最新）"; \
			echo "  3. File already exists → 该版本已发布（CI 或上一次本地发布已成功），PyPI 不允许重传"; \
			exit 1; \
		}
	@echo ""
	@echo "✅ Published to PyPI"
	@echo "   URL: https://pypi.org/project/recteon/$$(cd backend && python3 -c 'from recteon import __version__; print(__version__)')/"

# Publish to TestPyPI
publish-test: clean build test check-version
	@echo "→ Publishing to TestPyPI..."
	@TOKEN="$$PYPI_TEST_API_TOKEN"; \
	if [ -z "$$TOKEN" ]; then \
		for f in "$$HOME/.env" "$$HOME/.bash_env" "$$HOME/.recteon/.release-env"; do \
			if [ -f "$$f" ]; then \
				TOKEN=$$(bash -c 'source "$$1" 2>/dev/null && echo $$PYPI_TEST_API_TOKEN' _ "$$f"); \
				[ -n "$$TOKEN" ] && break; \
			fi; \
		done; \
	fi; \
	if [ -z "$$TOKEN" ]; then \
		echo "✗ Error: PYPI_TEST_API_TOKEN not set"; \
		exit 1; \
	fi; \
	cd backend && pipx run twine upload dist/* \
		-u __token__ -p "$$TOKEN" --non-interactive
	@echo "✓ Published to TestPyPI"

# =============================================================================
# Development Targets
# =============================================================================

# Install locally (for development)
install:
	@echo "→ [1/2] Building backend..."
	make build
	@echo "→ [2/2] Installing via pipx..."
	pipx install backend/ --force
	@echo "✓ Installed recteon from source"

# Development mode — uses venv for isolation (never pollutes system Python / pipx)
dev:
	@if [ ! -d "backend/.venv" ]; then \
		echo "→ Creating venv..."; \
		cd backend && python3 -m venv .venv; \
	fi
	@echo "→ Installing editable + test deps (~1-3 min)..."
	@cd backend && .venv/bin/pip install -e ".[test]" 2>&1 | tail -3 \
		|| { echo "✗ install failed"; exit 1; }
	@echo "✓ Installed in backend/.venv (isolated)"
	@echo "  Activate: source backend/.venv/bin/activate"
	@echo "  Test:     backend/.venv/bin/python -m pytest tests/"

clean:
	@echo "→ Cleaning..."
	cd frontend-v3 && rm -rf dist node_modules/.vite
	cd backend && rm -rf dist *.egg-info .pytest_cache build
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
	@echo "✓ Cleaned"

# Quick local test (build + install)
try: build install

# =============================================================================
# Debug Workflow
# =============================================================================

debug: debug-build debug-start debug-verify-isolation debug-test debug-test-mcp
	@echo ""
	@echo "=== 调试流程完成 ==="
	@echo "  ✓ [1/5] debug-build"
	@echo "  ✓ [2/5] debug-start"
	@echo "  ✓ [3/5] debug-verify-isolation"
	@echo "  ✓ [4/5] debug-test"
	@echo "  ✓ [5/5] debug-test-mcp"
	@echo ""
	@echo "服务运行在 http://127.0.0.1:8888"
	@echo ""
	@echo "请进行人工验证，确认无误后:"
	@echo "  make debug-stop     - 停止调试服务"
	@echo "  make pre-publish    - 预发布检查"
	@echo "  make publish        - 发布到 PyPI"

# Quick debug: build (skip clean/npm-ci) + start + seed — for visual inspection only
debug-quick: build-frontend-fast debug-start debug-seed
	@echo ""
	@echo "=== 快速调试就绪 ==="
	@echo "✓ 服务运行在 http://127.0.0.1:8888"
	@echo "✓ 测试数据已灌入"
	@echo ""
	@echo "停止: make debug-stop"

debug-build: clean build-frontend
	@echo "→ [1/3] clean + build-frontend (~1-3 min, depends on cache)..."
	@echo "→ [2/3] 验证静态文件..."
	@if [ ! -f "backend/recteon/static/index.html" ]; then \
		echo "✗ 错误: index.html 不存在"; \
		exit 1; \
	fi
	@echo "  ✓ 静态文件已更新"
	@echo "→ [3/3] Done"
	@echo "=== 调试构建完成 ==="
	@echo "下一步: make debug-start"

debug-start:
	@echo "→ 启动 debug backend (:8888, ~5s)..."
	@set -o pipefail; \
	mkdir -p $(LOG_DIR); \
	bash scripts/dev-server.sh start 2>&1 | tee $(LOG_DIR)/debug-start.log | tail -5 \
		|| { echo "✗ 启动失败, last 30 lines:"; tail -30 $(LOG_DIR)/debug-start.log; exit 1; }
	@echo "→ 等待服务稳定..."
	@sleep 2

debug-seed:
	@echo "=== 灌入测试数据 (~30s) ==="
	@set -o pipefail; \
	mkdir -p $(LOG_DIR); \
	BASE_URL="http://127.0.0.1:$(if $(PORT),$(PORT),8888)"; \
	if [ "$(PORT)" = "8888" ]; then echo "  ⚠ PORT=8888 与主 debug 相同，直接用 debug-seed 即可"; fi; \
	python3 scripts/seed-debug.py $$BASE_URL 2>&1 | tee $(LOG_DIR)/debug-seed.log | tail -10 \
		|| { echo "✗ seed 失败, last 30 lines:"; tail -30 $(LOG_DIR)/debug-seed.log; exit 1; }
	@echo "✓ 测试数据已灌入 (alice/bob/carol/dave, dave disabled)"

debug-verify-isolation:
	@echo ""
	@echo "=== 数据隔离验证 ==="
	@echo "→ 检查调试环境数据..."
	@DEBUG_COUNT=$$(curl -s http://127.0.0.1:8888/api/v1/entries 2>/dev/null | python3 -c "import sys,json; d=json.load(sys.stdin); print(len(d.get('items',[])))" 2>/dev/null || echo "0") && \
	if [ "$$DEBUG_COUNT" = "0" ]; then \
		echo "  ✓ 调试环境数据独立 (条目数: 0)"; \
	else \
		echo "  ℹ 调试环境条目数: $$DEBUG_COUNT"; \
	fi
	@echo "→ 检查数据库位置..."
	@PID=$$(pgrep -f "uvicorn recteon.main.*8888" | head -1) && \
	if [ -n "$$PID" ]; then \
		DB_PATH=$$(lsof -p $$PID 2>/dev/null | grep "recteon.db" | grep "/tmp/recteon-debug" | head -1 | awk '{print $$NF}') && \
		if [ -n "$$DB_PATH" ]; then \
			echo "  ✓ 调试服务使用独立数据库: $$DB_PATH"; \
		else \
			DB_PATH=$$(lsof -p $$PID 2>/dev/null | grep "recteon.db" | head -1 | awk '{print $$NF}') && \
			if echo "$$DB_PATH" | grep -q "recteon-debug"; then \
				echo "  ✓ 调试服务使用独立数据库: $$DB_PATH"; \
			else \
				echo "  ✗ 警告: 调试服务可能使用生产数据库: $$DB_PATH"; \
				echo "  建议: 停止服务并检查 scripts/dev-server.sh 环境变量"; \
			fi; \
		fi; \
	else \
		echo "  ⚠ 调试服务未运行"; \
	fi
	@echo "→ 检查生产数据库是否被污染..."
	@PROD_TEST_COUNT=$$(curl -s http://127.0.0.1:8080/api/v1/entries 2>/dev/null | python3 -c "import sys,json; try: d=json.load(sys.stdin); print(sum(1 for e in d.get('items',[]) if 'e2e-' in e.get('slug','') or 'test-' in e.get('slug',''))) except: print('0')" 2>/dev/null || echo "0") && \
	if [ "$$PROD_TEST_COUNT" = "0" ]; then \
		echo "  ✓ 生产数据库无测试数据污染"; \
	else \
		echo "  ✗ ✗ ✗ 严重警告: 生产数据库发现 $$PROD_TEST_COUNT 条测试数据!"; \
		echo "    立即检查并清理污染数据!"; \
		echo "    命令: curl http://127.0.0.1:8080/api/v1/entries | grep 'e2e-'"; \
	fi
	@echo "✓ 数据隔离验证完成"

debug-stop:
	@bash scripts/dev-server.sh stop
	@echo "→ 清理调试数据..."
	@rm -rf /tmp/recteon-debug 2>/dev/null || true
	@echo "✓ 调试数据已清理"

debug-restart:
	@bash scripts/dev-server.sh restart
	@echo "→ 等待服务稳定..."
	@sleep 2

# 额外调试实例（多实例跨 host 测试，如 P6 验收 :8889 模拟外部 Recteon）
# 用法: make debug-extra PORT=8889   /   make debug-extra-stop PORT=8889
# 数据隔离: /tmp/recteon-debug-{PORT}/，pid/log 也按 PORT 区分，与主 debug(:8888) 互不干扰
debug-extra:
	@if [ -z "$(PORT)" ]; then echo "✗ 用法: make debug-extra PORT=8889"; exit 1; fi
	@if [ "$(PORT)" = "8888" ]; then echo "✗ 主 debug 用 make debug-start；extra 实例请用其他端口"; exit 1; fi
	@PORT=$(PORT) bash scripts/dev-server.sh start

debug-extra-stop:
	@if [ -z "$(PORT)" ]; then echo "✗ 用法: make debug-extra-stop PORT=8889"; exit 1; fi
	@if [ "$(PORT)" = "8888" ]; then echo "✗ 主 debug 用 make debug-stop；extra 实例请用其他端口"; exit 1; fi
	@PORT=$(PORT) bash scripts/dev-server.sh stop
	@rm -rf /tmp/recteon-debug-$(PORT) 2>/dev/null || true

debug-extra-status:
	@if [ -z "$(PORT)" ]; then echo "✗ 用法: make debug-extra-status PORT=8889"; exit 1; fi
	@PORT=$(PORT) bash scripts/dev-server.sh status

debug-test:
	@echo "=== E2E 测试安全启动 ==="
	@echo "→ Step 1: 运行前置安全检查..."
	@E2E_GUARD_ENABLED=1 NONINTERACTIVE=1 \
	  RC_SRC_DIR=$(CURDIR)/frontend-v3/src \
	  RC_STATIC_INDEX=$(CURDIR)/backend/recteon/static/index.html \
	  bash scripts/e2e-safety-check.sh || exit 1
	@echo ""
	@echo "→ Step 2: 启动 E2E 测试 (带数据隔离保护)..."
	@E2E_GUARD_ENABLED=1 NONINTERACTIVE=1 PORT=$(if $(PORT),$(PORT),8888) bash scripts/run-e2e-tests.sh

debug-test-mcp:
	@echo "=== MCP Server 集成测试 ==="
	@echo "→ 检查 Recteon 后端是否运行..."
	@if ! curl -s http://127.0.0.1:$(if $(PORT),$(PORT),8888)/health > /dev/null 2>&1; then \
		echo "✗ 错误: Recteon 调试服务未运行"; \
		echo "   请先运行: make debug-start"; \
		exit 1; \
	fi
	@echo "✓ Recteon 后端已启动"
	@echo ""
	@echo "→ 运行 MCP Server 单元测试..."
	cd packages/mcp-server && npm test
	@echo ""
	@echo "→ 运行 MCP Server 集成测试..."
	@echo "  注意: 集成测试需要 API Key"
	@if [ -z "$$RECTEON_API_KEY" ]; then \
		echo "  ⚠ RECTEON_API_KEY 未设置，部分测试可能失败"; \
		echo "  建议: export RECTEON_API_KEY=your_api_key"; \
	fi
	cd packages/mcp-server && RECTEON_URL=http://127.0.0.1:$(if $(PORT),$(PORT),8888) RECTEON_API_KEY=$$RECTEON_API_KEY npm run test:integration || echo "  ⚠ 集成测试失败（可能需要 API Key）"
	@echo ""
	@echo "→ 运行 MCP Server E2E 测试..."
	cd frontend-v3 && E2E_GUARD_ENABLED=1 BASE_URL=http://127.0.0.1:$(if $(PORT),$(PORT),8888) npx playwright test e2e/mcp-server.spec.ts --reporter=line
	@echo ""
	@echo "✓ MCP 测试流程完成"

debug-test-remote:
	@echo ""
	@echo "=== Remote CLI Mode Tests ==="
	@bash scripts/debug-remote-cli.sh test

debug-status:
	@bash scripts/dev-server.sh status || true

# =============================================================================
# MCP Server Targets
# =============================================================================

build-mcp:
	@echo "→ Building MCP Server..."
	cd packages/mcp-server && npm run build
	@echo "✓ MCP Server built"

test-mcp-unit:
	@echo "→ Running MCP Server unit tests..."
	cd packages/mcp-server && npm run test:unit
	@echo "✓ MCP unit tests passed"

test-mcp:
	@echo "→ Running MCP Server unit tests (integration/e2e separated)..."
	cd packages/mcp-server && npm test
	@echo "✓ MCP unit tests passed"

pre-publish-npm: test-mcp-unit
	@echo "→ Dry-run npm publish..."
	cd packages/mcp-server && npm publish --access public --dry-run
	@echo "✓ MCP Server pre-publish checks passed (dry-run OK)"
	@echo "  Note: npm publish automatically runs prepublishOnly (build + test:unit)"
publish-npm-dry:
	@echo "→ Dry-run npm publish..."
	cd packages/mcp-server && npm publish --access public --dry-run
	@echo "✓ Dry-run complete"

publish-npm:
	@if [ "$(FORCE_LOCAL_PUBLISH)" != "1" ]; then \
		echo ""; \
		echo "✗ 已禁用默认本地 npm 发布，避免与 GitHub Deployments (publish-npm.yml) 重复发布冲突。"; \
		echo "  标准发布流程：make ship → 填 CHANGELOG.md → git tag -f → git push && git push --tags"; \
		echo "  仅在 CI 不可用需紧急兜底时执行：make publish-npm FORCE_LOCAL_PUBLISH=1"; \
		echo ""; \
		exit 1; \
	fi
	@echo ""
	@echo "⚠️  你正在走【应急本地发布】路径（FORCE_LOCAL_PUBLISH=1，跳过 CI）。"
	@echo "    正常流程请用：make ship（涉及 mcp-server 改动时会自动 bump）→ git push --tags"
	@echo "    CI 的 publish-npm.yml 会自动上传；本命令仅用于兜底。"
	@echo ""
	@echo "→ Publishing MCP Server to npm..."
	cd packages/mcp-server && npm publish --access public
	@echo "✓ Published @recteon/mcp-server"

# =============================================================================
# Documentation Consistency Checks
# =============================================================================

# Check documentation consistency with code
check-docs:
	@echo "=== 检查文档一致性 ==="
	@echo "→ 检查环境变量..."
	@bash scripts/check_doc_consistency.sh
	@echo "✓ 文档一致性检查完成"

# Check for old-style environment variables
check-env-vars:
	@echo "=== 检查环境变量命名 ==="
	@grep -rE "RECTEON_(DATA_DIR|DB_PATH|HOST|PORT|API_KEY|CORS_ORIGINS|ALLOWED_PATHS)" \
	  README.md backend/README.md docs/ --include="*.md" 2>/dev/null | \
	  grep -v "STORAGE__\|SERVER__\|CLEANUP__\|LIMITS__\|LOGGING__\|^[[:space:]]*#" | \
	  grep -E "(\||\`).*RECTEON_(DATA_DIR|DB_PATH|HOST|PORT)" | \
	  head -20 | sed 's/^/  ⚠ /' || echo "  ✓ 未发现旧格式环境变量"

# Full documentation audit
doc-audit: check-docs
	@echo "=== 文档审计完成 ==="
	@echo "请检查上述输出，修复不一致的文档"

## Check documentation sync with code (comprehensive)
check-doc-sync:
	@echo "=== 文档同步检查 ==="
	@echo "→ 检查功能特性文档..."
	@python3 scripts/doc-sync/check_feature_sync.py || true
	@echo "→ 检查版本同步..."
	@python3 scripts/sync_versions.py --check || true
	@echo "→ 检查 API 文档..."
	@python3 scripts/doc-sync/check_api_docs.py || true
	@echo "→ 生成功能矩阵..."
	@python3 scripts/doc-sync/generate_feature_matrix.py
	@echo "=== 检查完成 ==="

## Auto-update documentation where possible
update-docs:
	@echo "=== 自动更新文档 ==="
	@python3 scripts/doc-sync/generate_feature_matrix.py
	@echo "✓ FEATURES.md 已更新"
	@echo ""
	@echo "注意：README.md 等需要手动更新"

# Setup local .claude/ .opencode/ after clone
setup-local:
	@bash scripts/setup-local-config.sh

# Setup Git hooks for automatic documentation checking
setup-hooks:
	@echo "=== 安装 Git Hooks ==="
	@bash scripts/setup-doc-automation.sh
	@echo "✓ Git hooks 安装完成"
	@echo ""
	@echo "本地保护（pre-commit hook）："
	@echo "  - 版本文件变更时强制检查版本一致性"
	@echo "  - 每次提交输出文档更新 checklist"
	@echo ""
	@echo "云端保护（GitHub Actions，push 后自动触发）："
	@echo "  - ci.yml: 后端测试 + 前端构建 + 文档一致性"
	@echo "  - publish.yml: push vX.Y.Z tag 时自动发布"
