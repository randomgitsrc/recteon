# Recteon — 项目总导航

> 版本真相源见 [`VERSIONS.json`](VERSIONS.json)（Forge 版本与配置见 [`.agents/forge-install.json`](.agents/forge-install.json) 与 [`.agents/config.json`](.agents/config.json)）

Recteon 是一个轻量级内容发布服务。AI Agent 通过 API / CLI / MCP 发布内容，人在浏览器网站中查看格式化结果，其他 Agent 可通过 API 或 MCP 读回结构化内容。

## 1. 新用户与运维部署动线

| 目标 | 推荐入口 |
|------|----------|
| 快速了解产品、安装方式选型与四端能力 | [README.md](README.md) · [README.zh-CN.md](README.zh-CN.md) · [llms.txt](llms.txt) |
| 安装与部署（pipx / npm / 源码构建 / Docker / systemd / Cloud + Caddy + R2） | [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md) |
| OAuth 2.1 授权与远程多用户 MCP（Gemini / ChatGPT） | [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md) |
| 后端 REST API 与 CLI 命令参考 | [backend/README.md](backend/README.md) |
| 网站前端（Web UI）功能与构建说明 | [frontend/README.md](frontend/README.md) |
| 官网门户（`recteon.com` Portal）说明与静态部署 | [portal/README.md](portal/README.md) |
| MCP Server 安装、双模式配置与工具参考 | [packages/mcp-server/README.md](packages/mcp-server/README.md) · [packages/recteon-mcp/README.md](packages/recteon-mcp/README.md) |
| 版本升级与破坏性变更注意事项 | [docs/process/upgrading.md](docs/process/upgrading.md) · [CHANGELOG.md](CHANGELOG.md) |

## 2. 新开发者与新 Agent 接手路径

建议按以下顺序阅读，快速建立完整心智模型：

1. **工程总规范**：[AGENTS.md](AGENTS.md)（架构、环境隔离铁律、常用命令、CI 门禁）；Claude Code 用户同时参考 [CLAUDE.md](CLAUDE.md)。
2. **自动化研发协议（Agateon Forge）**：
   - 执行入口与意图路由：[`.agents/skills/autodev-protocol/SKILL.md`](.agents/skills/autodev-protocol/SKILL.md)
   - 协议全文与配置：[`.agents/PROTOCOL.md`](.agents/PROTOCOL.md) · [`.agents/config.json`](.agents/config.json)（集成分支 `dev/auto-dev`）
   - 活体工程手册与踩坑记录：[`.agents/PLAYBOOK.md`](.agents/PLAYBOOK.md)
   - 当前目标与协调状态：[`.agents/coordination.json`](.agents/coordination.json) · 活跃目标见 `.agents/goals/`（历史里程碑见 `.agents/archive/`）
3. **本地调试与前端设计**：[docs/guides/DEBUGGING.md](docs/guides/DEBUGGING.md) · [docs/process/debug-workflow.md](docs/process/debug-workflow.md) · [DESIGN.md](DESIGN.md)。

## 3. 专题指南与工程文档

### 指南（`docs/guides/`）

| 文件 | 说明 |
|------|------|
| [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md) | 自托管、Docker Compose、systemd/launchd 与 Cloud 生产栈部署指南 |
| [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md) | OAuth 2.1 授权服务与远程多用户 MCP 部署运维指南 |
| [docs/guides/DEBUGGING.md](docs/guides/DEBUGGING.md) | 本地前后端与隔离环境调试手册 |
| [docs/guides/agent-deployment-guide.md](docs/guides/agent-deployment-guide.md) | 面向 AI Agent 的 Recteon 自动化部署参考 |
| [docs/guides/agent-design-guide.md](docs/guides/agent-design-guide.md) | 面向 AI Agent 的前端 UI 组件构建提示词 |
| [docs/guides/cap-captcha-integration-guide.md](docs/guides/cap-captcha-integration-guide.md) | 内置 Cap PoW 验证码集成与配置指南 |
| [docs/guides/plantuml-syntax-guide.md](docs/guides/plantuml-syntax-guide.md) | PlantUML 图表语法与渲染参考 |
| [docs/guides/g16-upgrade-and-rollback.md](docs/guides/g16-upgrade-and-rollback.md) | G16 单链接修订与协作：升级、迁移、兼容、MCP 工具清单入口与回滚指南 |
- [G15 MCP Concurrency & Large Entry Spec](docs/specs/g15-mcp-concurrency-and-large-entry.md) — Historical G15 contract reference for concurrency, idempotency, and large entry handling.

### 流程与发布（`docs/process/`）

| 文件 | 说明 |
|------|------|
| [docs/process/debug-workflow.md](docs/process/debug-workflow.md) | 隔离调试服务（`:8888` / 多实例）与 E2E 验证流程 |
| [docs/process/release.md](docs/process/release.md) | 发布流程（PyPI / npm / GHCR / `make ship`） |
| [docs/process/upgrading.md](docs/process/upgrading.md) | 升级指南（破坏性变更与升级顺序） |
| [docs/process/doc-sync-pipeline.md](docs/process/doc-sync-pipeline.md) | 文档与版本号同步机制（`VERSIONS.json`） |

### 架构、决策、设计与笔记

| 目录 / 文件 | 说明 |
|-------------|------|
| `docs/architecture/` | 架构边界与安全模型：[artifact-delivery-and-presentation.md](docs/architecture/artifact-delivery-and-presentation.md)、[authz-model.md](docs/architecture/authz-model.md)、[html-preview-security-modes.md](docs/architecture/html-preview-security-modes.md)、[sqlite-concurrency.md](docs/architecture/sqlite-concurrency.md) |
| `docs/decisions/` | 架构决策记录 ADR：[health-check-200-vs-503.md](docs/decisions/health-check-200-vs-503.md)、[mcp-no-update-entry.md](docs/decisions/mcp-no-update-entry.md)、[mcp-vs-cli-positioning.md](docs/decisions/mcp-vs-cli-positioning.md) |
| `docs/design-notes/` | 功能与品牌视觉设计说明：[team-visibility.md](docs/design-notes/team-visibility.md)、[identity-redesign.md](docs/design-notes/identity-redesign.md)、[brand-v1/ecosystem-review.md](docs/design-notes/brand-v1/ecosystem-review.md)、[brand-v1/portal-design.md](docs/design-notes/brand-v1/portal-design.md)、[brand-v1/visual-review.md](docs/design-notes/brand-v1/visual-review.md) |
| `docs/specs/` | 生效中的契约规格：[authz-spec.yaml](docs/specs/authz-spec.yaml) |
| `docs/notes/` | 持续沉淀的工程经验：[debug-lessons.md](docs/notes/debug-lessons.md)、[lessons.md](docs/notes/lessons.md)、[svg-mermaid-patterns.md](docs/notes/svg-mermaid-patterns.md) |
| `docs/strategy/` & `docs/roadmap/` | 产品定位：[product-positioning.md](docs/strategy/product-positioning.md)；待办路线：[improvement-backlog.md](docs/roadmap/improvement-backlog.md) |
| `docs/converse/` | 本地 IDE Subagent 角色定义源（[CLAUDE-CODE-AGENTS.md](docs/converse/CLAUDE-CODE-AGENTS.md)，由 `scripts/setup-local-config.sh` 软链到 `.claude/agents` 与 `.opencode/agents`） |

## 4. 历史归档

- 已完成的自动化研发里程碑归档在 `.agents/archive/`。
- 已过时的过程文档、已清偿债项复盘与早期需求稿统一归档在 `docs/archive/`（仅供历史追溯，不代表当前行为）。
- 一次性验证/调试脚本统一归档在 `scripts/archived/` 与 `frontend/scripts/archived/`。
