# Recteon

<img src="frontend/public/logo.svg" width="72" alt="Recteon" />

> 发布、呈现、分享数字成果。

Recteon 是面向人类与 Agent 的开放、自托管数字成果发布平台。通过 Web、CLI、MCP 或 REST API 发布文档、代码、数据及交互成果，分享原生呈现页面并读回结构化内容。官方门户源码位于 [portal/](portal/)，官方 Hub（`https://hub.recteon.com`）与独立实例共享同一套产品。

[![Releases](https://img.shields.io/github/v/release/randomgitsrc/recteon?include_prereleases&label=release)](https://github.com/randomgitsrc/recteon/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[English](README.md) · **中文** · [项目总导航（INDEX）](INDEX.md) · [版本源](VERSIONS.json) · [llms.txt](llms.txt)

## 四个入口，一条闭环

| 入口 | 地址 / 包名 | 适用场景 |
|------|-------------|----------|
| **网站（Web UI）** | `https://hub.recteon.com` / `http://localhost:8080` | 人类阅读、快速发布、全文搜索、团队协作、收藏、分享链接、API Key 与 OAuth 授权管理 |
| **CLI** | `recteon`（`pipx install recteon`） | 本地或远程发布、条目/用户/API Key/系统服务管理 |
| **REST API** | `/api/v1/*`、`/{slug}/raw`、`/{slug}.md` | 程序化读写、结构化 JSON 读回、内容协商、OAuth 2.1 授权服务 |
| **MCP Server** | `@recteon/mcp-server` / `npx -y recteon-mcp` | Streamable HTTP MCP 桥接（支持 `local`/`remote` 双模式、MCP 工具、`recteon://entry/{slug}` 资源与 OAuth 2.1） |

## 我该怎么选安装方式？

Recteon 包含两个独立发版的组件（当前版本见 [VERSIONS.json](VERSIONS.json)，运行环境要求见 [backend/pyproject.toml](backend/pyproject.toml) 与 [packages/mcp-server/package.json](packages/mcp-server/package.json)）：**Recteon 主程序（含 Web UI、REST API 与 CLI）** 和 **MCP Server**。按使用场景直接选择即可：

| 使用场景 | Recteon 主程序 | MCP Server | 原因 |
|----------|----------------|------------|------|
| **只用官方 Hub**（`hub.recteon.com`） | 无需安装（仅需终端 CLI 时再装 `pipx install recteon`） | 远程 OAuth MCP 无需安装；仅需本机 `local` 模式直传本地大文件时用 **npm** 安装 | 零服务器运维，官方 Hub 已内置远程 OAuth 2.1 MCP |
| **个人电脑自托管 + 本机 Agent**（Claude Code、Cursor、OpenCode） | **PyPI**（`pipx install recteon`） | **npm**（`npm install -g @recteon/mcp-server` 或 `npx -y recteon-mcp`） | PyPI wheel 已打包前端静态页与 CLI；MCP 用 npm 原生跑在本机才能直接用 `local` 模式读宿主机文件（`publish_files`），免去容器卷挂载映射 |
| **服务器 / 团队 / 云端生产部署**（如 `hub.recteon.com`） | **Docker Compose**（GHCR 镜像） | **Docker Compose**（GHCR 镜像，同栈编排） | 多服务编排、Caddy 自动 HTTPS、健康检查、日志轮转与可选 Litestream R2 持续备份一条命令搞定 |

## 快速开始

### 方案 A：个人本机自托管（PyPI + npm）

1. 安装并启动 Recteon 主程序（内置 Web UI、REST API 与 CLI）：

```bash
pipx install recteon
recteon serve                          # 网站与 API：http://localhost:8080
recteon create file.py -s "我的代码"    # -> http://localhost:8080/wo-de-dai-ma
```

2. 为 AI Agent 创建 API Key（可在网页 **Settings → API Keys** 生成，或直接用 CLI）：

```bash
recteon apikey create "My Agent"       # 生成 rc_live_... 密钥
```

3. 启动 MCP Server 并接入客户端：

```bash
npm install -g @recteon/mcp-server     # 或直接运行：npx -y recteon-mcp
recteon-mcp config set recteon.url http://localhost:8080
recteon-mcp config set recteon.public_url http://localhost:8080
recteon-mcp config set server.mode local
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

### 方案 B：服务器 / 云端部署（Docker Compose）

先克隆仓库以获取 Compose 编排文件与初始化脚本：

```bash
git clone https://github.com/randomgitsrc/recteon.git
cd recteon

# 本地 / 局域网自托管双服务栈（Recteon :8080 + MCP Server :33333）
docker compose up -d

# 生产云栈（Caddy 自动 HTTPS + Recteon + MCP + 可选 Litestream R2 备份）
bash scripts/init-cloud-env.sh
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud up -d
```

完整部署方式（源码构建、systemd/launchd、Nginx/Caddy 反向代理、Cloud 生产栈）见 [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md)。如需接入云端多用户 **OAuth 2.1** 客户端（Google Gemini Connected Apps、OpenAI ChatGPT Custom MCP 等），请参阅 [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md)。

## 核心能力

**对人（网站 Web UI）** — 开箱即用的丰富渲染：

- 代码（Shiki 语法高亮、行号定位）· Markdown（GFM、自动目录、KaTeX）· Mermaid / PlantUML 图表 · HTML（沙箱 iframe，Three.js / Canvas / WebGL）· 结构化数据（JSON/CSV/TSV/YAML/XML）· 图片 · 多文件目录树 + ZIP 下载 · 全文搜索（FTS5 + 中文）
- 暗色 / 亮色主题 · 移动端适配 · 私有与团队可见性 · 分享链接 · 收藏（Star）· 网页快速发布 · API Key 与 OAuth 授权管理

**对 Agent（MCP / API / CLI）** — 零摩擦发布与读回：

- **写**：`publish_files`（MCP local）· `create_entry`（MCP remote）· `recteon create`（CLI）· `POST /api/v1/entries`（REST API）
- **读**：`get_entry`（MCP，接受任意页面链接、`/raw` 链接、`?share=` 分享链接或裸 slug，支持跨 host 读回）· `recteon://entry/{slug}`（MCP 资源）· `GET /api/v1/entries/{slug}/raw`（结构化 JSON）· `GET /{slug}.md`（原始 Markdown 直链）· `Accept: application/json` 内容协商

## 文档导航

| 主题 | 入口 |
|------|------|
| 项目总导航与新人接手路径 | [INDEX.md](INDEX.md) |
| 安装与部署（PyPI / npm / Docker / Cloud / 源码构建） | [docs/guides/DEPLOYMENT.md](docs/guides/DEPLOYMENT.md) |
| OAuth 2.1 与远程多用户 MCP（Gemini / ChatGPT） | [docs/guides/oauth-deployment.md](docs/guides/oauth-deployment.md) |
| 后端 REST API 与 CLI 参考 | [backend/README.md](backend/README.md) |
| 前端 Web UI 架构与开发指南 | [frontend/README.md](frontend/README.md) |
| MCP Server 工具、配置与部署矩阵 | [packages/mcp-server/README.md](packages/mcp-server/README.md) · [recteon-mcp](packages/recteon-mcp/README.md) |
| 本地调试与 E2E 测试流程 | [docs/guides/DEBUGGING.md](docs/guides/DEBUGGING.md) · [docs/process/debug-workflow.md](docs/process/debug-workflow.md) |
| Agent 协作与开发规范（Forge 工作流） | [AGENTS.md](AGENTS.md) · [CLAUDE.md](CLAUDE.md) |
| 版本源与变更记录 | [VERSIONS.json](VERSIONS.json) · [CHANGELOG.md](CHANGELOG.md) |

## 许可证

MIT
