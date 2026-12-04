# Recteon — 项目导航

> Backend/Frontend v0.1.0 · MCP Server v0.1.0

Recteon 是一个轻量级内容发布服务。AI Agent 通过 API / CLI / MCP 发布内容，人在浏览器里查看格式化结果，其他 Agent 可通过 API 或 MCP 读回结构化内容。

## 快速入口

| 目的 | 文件 |
|------|------|
| 了解项目 | `README.md` / `README.zh-CN.md` |
| 开始开发 | `CLAUDE.md`（Claude Code）/ `AGENTS.md`（OpenCode / 其他 Agent） |
| 自动化接力任务 | `.agents/HANDOFF.md`（下轮入口）· `.agents/TASKS.yaml`（任务状态机）· `.agents/PROTOCOL.md`（协议全文） |
| 部署运行 | `docs/guides/DEPLOYMENT.md` |
| OAuth 2.1 与远程 MCP 部署（Gemini / ChatGPT） | `docs/process/oauth-deployment.md` |
| MCP Server 使用与配置 | `packages/mcp-server/README.md` |
| 后端 API 与 CLI 参考 | `backend/README.md` |
| 本地调试 | `docs/guides/DEBUGGING.md` |
| Agent 部署与 UI 提示词 | `docs/guides/agent-deployment-guide.md` · `docs/guides/agent-design-guide.md` |

## 开发与运维流程（`docs/process/`）

| 文件 | 说明 |
|------|------|
| `~/.agate/current/agate/WORKFLOW.md` | 当前主流程（P0–P8 子 Agent 编排，[agate](https://github.com/randomgitsrc/agateon)） |
| `docs/process/oauth-deployment.md` | OAuth 2.1 授权服务与远程多用户 MCP 部署运维指南 |
| `docs/process/release.md` | 发布流程（PyPI / npm / `make ship`） |
| `docs/process/upgrading.md` | 升级指南（破坏性变更 / 升级顺序 / 注意事项，按版本追加） |
| `docs/process/debug-workflow.md` | 调试工作流 |
| `docs/process/doc-sync-pipeline.md` | 文档与版本同步规则 |
| `docs/process/env-check-protocol.md` | 任务启动前环境自检协议 |
| `docs/process/gstack-review-guide.md` | 评审角色手册（`/review` `/cso` 等） |
| `docs/process/subagent-dispatch-guide.md` | 子 Agent 派发规范 |

## 架构、设计、决策与路线

| 目录 / 文件 | 说明 |
|-------------|------|
| `docs/architecture/` | 架构边界与安全模型（`authz-model.md`、`html-preview-security-modes.md`、`sqlite-concurrency.md`） |
| `docs/design-notes/` | 功能设计说明（`team-visibility.md` 等） |
| `docs/decisions/` | 架构决策记录 ADR（`health-check-200-vs-503.md`、`mcp-no-update-entry.md`、`mcp-vs-cli-positioning.md`） |
| `docs/specs/` | 生效中的契约规格（`authz-spec.yaml`） |
| `docs/notes/` | 持续沉淀的踩坑经验（`lessons.md`、`debug-lessons.md`、`svg-mermaid-patterns.md` 等） |
| `docs/strategy/` | 产品定位与方向（`product-positioning.md`） |
| `docs/roadmap/improvement-backlog.md` | 待办改进项与演进路线 |
| `docs/converse/` | 本地 Agent 角色定义源（由 `scripts/setup-local-config.sh` 软链到 `.claude/agents` 与 `.opencode/agents`） |

## 归档与历史记录

- 编排状态（任务看板 `tasks/active-tasks.md`、已完成任务产物、评审/复盘、计划与日志）统一在 agate 工作区 `{AGATE_WORKSPACE}/`（默认 `agate-workspace/`），**不属于本仓库版本控制**。
- 已过时的过程文档与历史需求稿归档在 `docs/archive/`（如 `multi-device-guide.md`、`plantuml-rendering-feasibility.md`、`recteon-star-function-20260812.md`、`recteon-web-publish-20261001.md`），仅供追溯，不代表当前行为。
