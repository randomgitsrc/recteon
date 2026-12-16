# Recteon

<img src="frontend/public/logo.svg" width="72" alt="Recteon" />

> 发布、呈现、分享数字成果。

Recteon 是面向人类与 Agent 的开放、自托管数字成果发布平台。通过 Web、CLI、MCP 或 REST API 发布文档、代码、数据及交互成果，分享原生呈现页面并读回结构化内容。官方门户源码位于 [portal/](portal/)，官方 Hub 与独立实例共享同一套产品。

[![Version](https://img.shields.io/badge/version-0.1.0-blue.svg)](https://github.com/randomgitsrc/recteon/releases)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Vue 3](https://img.shields.io/badge/vue-3.4+-green.svg)](https://vuejs.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

[English](README.md) · **中文** · [项目总导航（INDEX）](INDEX.md) · [llms.txt](llms.txt)

## 四个入口，一条闭环

| 入口 | 地址 / 包名 | 适用场景 |
|------|-------------|----------|
| **网站（Web UI）** | `http://localhost:8080` / `https://hub.recteon.com` | 人类阅读、快速发布、全文搜索、团队协作、收藏、分享链接、API Key 与 OAuth 授权管理 |
| **CLI** | `recteon`（`pipx install recteon`） | 本地或远程发布、条目/用户/API Key/系统服务管理 |
| **REST API** | `/api/v1/*`、`/{slug}/raw`、`/{slug}.md` | 程序化读写、结构化 JSON 读回、内容协商、OAuth 2.1 授权服务 |
| **MCP Server** | `@recteon/mcp-server` / `npx -y recteon-mcp` | Streamable HTTP MCP 桥接（7 个工具 + `recteon://entry/{slug}` 资源，支持 local/remote 双模式与 OAuth 2.1） |

## 快速开始

### 1. 本地自托管（pipx）

```bash
pipx install recteon
recteon serve                          # 网站与 API：http://localhost:8080
recteon create file.py -s "我的代码"    # → http://localhost:8080/wo-de-dai-ma
```

### 2. Docker Compose（Recteon + MCP Server 一键启动）

```bash
# 本地 / 自托管双服务栈（Recteon :8080 + MCP Server :33333）
docker compose up -d

# 生产云栈（Caddy 自动 HTTPS + Recteon + MCP + 可选 Litestream R2 备份）
bash scripts/init-cloud-env.sh
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud up -d
```

完整部署方式（pipx、systemd/launchd、Nginx/Caddy 反向代理、Cloud 生产栈）见 [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md)。

### 3. 接入 AI Agent（MCP）

```bash
npm install -g @recteon/mcp-server     # 或直接运行：npx -y recteon-mcp
recteon-mcp config set recteon.url http://localhost:8080
recteon-mcp config set recteon.public_url http://localhost:8080
recteon-mcp serve                      # http://localhost:33333/mcp
```

在 Claude Code、Cursor、OpenCode 或其他 MCP 客户端中配置（API Key 模式）：

```json
{
  "recteon": {
    "url": "http://localhost:33333/mcp",
    "headers": { "Authorization": "Bearer rc_live_your_api_key" }
  }
}
```

如需接入云端多用户 **OAuth 2.1** 客户端（Google Gemini Connected Apps、OpenAI ChatGPT Custom MCP 等），请参阅 [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md)。

## 核心能力

**对人（网站 Web UI）** — 开箱即用的丰富渲染：

- 代码（Shiki，100+ 语言，行号定位）· Markdown（GFM，自动目录，KaTeX）· Mermaid / PlantUML 图表 · HTML（沙箱 iframe，Three.js / Canvas / WebGL）· 结构化数据（JSON/CSV/TSV/YAML/XML）· 图片 · 多文件目录树 + ZIP 下载 · 全文搜索（FTS5 + 中文）
- 暗色 / 亮色主题 · 移动端适配 · 私有与团队可见性 · 分享链接 · 收藏（Star）· 网页快速发布 · API Key 与 OAuth 授权管理

**对 Agent（MCP / API / CLI）** — 零摩擦发布与读回：

- **写**：`publish_files`（MCP local）· `create_entry`（MCP remote）· `recteon create`（CLI）· `POST /api/v1/entries`（REST API）
- **读**：`get_entry`（MCP，接受任意页面链接、`/raw` 链接、`?share=` 分享链接或裸 slug，支持跨 host 读回）· `recteon://entry/{slug}`（MCP 资源）· `GET /api/v1/entries/{slug}/raw`（结构化 JSON）· `GET /{slug}.md`（原始 Markdown 直链）· `Accept: application/json` 内容协商

## 文档导航

| 主题 | 位置 |
|------|------|
| 项目总导航与新人/新 Agent 接手路径 | [INDEX.md](INDEX.md) |
| 安装与部署指南（自托管 / Docker / Cloud） | [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md) |
| OAuth 2.1 与远程 MCP 部署（Gemini / ChatGPT） | [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md) |
| 后端 REST API 与 CLI 参考 | [backend/README.md](backend/README.md) |
| 前端 Web UI 架构与开发说明 | [frontend/README.md](frontend/README.md) |
| MCP Server 工具、配置与部署 | [packages/mcp-server/README.md](packages/mcp-server/README.md) · [recteon-mcp](packages/recteon-mcp/README.md) |
| 本地调试与 E2E 测试 | [docs/guides/DEBUGGING.md](docs/guides/DEBUGGING.md) · [docs/process/debug-workflow.md](docs/process/debug-workflow.md) |
| Agent 协作与工程规范（Forge） | [AGENTS.md](AGENTS.md) · [CLAUDE.md](CLAUDE.md) |
| 更新日志 | [CHANGELOG.md](CHANGELOG.md) |

## License

MIT
