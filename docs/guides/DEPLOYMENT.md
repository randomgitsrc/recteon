# Recteon 部署与使用指南

> 完整的环境选型、安装部署、配置参考、使用教程与排障说明。
>
> - 版本真相源：[`VERSIONS.json`](../../VERSIONS.json) · [GitHub Releases](https://github.com/randomgitsrc/recteon/releases)
> - 可选 **OAuth 2.1 授权服务与远程多用户 MCP（Google Gemini / OpenAI ChatGPT 接入）**：请参阅 [OAuth 部署与运维指南](./oauth-deployment.md)

## 目录

1. [场景选型：主程序与 MCP Server 分别怎么装](#场景选型主程序与-mcp-server-分别怎么装)
2. [环境要求](#环境要求)
3. [安装与启动](#安装与启动)
4. [配置说明](#配置说明)
5. [MCP Server 部署](#mcp-server-部署)
6. [使用教程](#使用教程)
7. [卸载清理](#卸载清理)
8. [故障排除](#故障排除)
9. [Cloud 生产就绪部署方案与外部资源治理](#cloud-生产就绪部署方案与外部资源治理)

---

## 场景选型：主程序与 MCP Server 分别怎么装

Recteon 由两个独立发版的组件构成：**Recteon 主程序（含 Web UI、REST API 与 CLI）** 与 **MCP Server**。请按你的拓扑选择，不必把所有方式都装一遍：

| 使用场景 | Recteon 主程序 | MCP Server | 说明 |
| :--- | :--- | :--- | :--- |
| **只用官方 Hub**（`https://hub.recteon.com`） | 无需安装（仅需终端 CLI 时再装 `pipx install recteon`） | 远程 OAuth MCP 无需安装；仅需本机 `local` 模式直传本地大文件时用 **npm** 安装 | 零服务器运维，官方 Hub 已内置远程 OAuth 2.1 MCP |
| **个人电脑自托管 + 本机 Agent**（Claude Code / Cursor / OpenCode） | **PyPI**（`pipx install recteon`） | **npm**（`npm install -g @recteon/mcp-server` 或 `npx -y recteon-mcp`） | PyPI wheel 已内置构建好的前端静态资源与 CLI；MCP 用 npm 原生跑在本机可直接通过 `local` 模式读取宿主机文件，无需容器卷挂载映射 |
| **服务器 / 团队 / 云端生产部署**（如 `hub.recteon.com`） | **Docker Compose**（GHCR 镜像） | **Docker Compose**（GHCR 镜像，同栈编排） | 多服务编排、Caddy 自动 HTTPS、健康检查、日志轮转与可选 Litestream R2 备份一条命令到位 |

---

## 环境要求

运行时最低版本以源码清单为准（代码即事实，不在此硬编码具体小版本）：

- **Recteon 主程序（Python）**：见 [`backend/pyproject.toml`](../../backend/pyproject.toml) 的 `requires-python`
- **MCP Server（Node.js）**：见 [`packages/mcp-server/package.json`](../../packages/mcp-server/package.json) 的 `engines.node`
- **从源码构建前端（Node.js）**：见 [`frontend/package.json`](../../frontend/package.json) 的 `engines.node`
- **服务器 / 容器部署**：Docker Engine + Docker Compose v2

---

## 安装与启动

### 方式一：PyPI / pipx 安装（个人本机与 CLI 推荐）

[pipx](https://pypa.github.io/pipx/) 会自动创建隔离虚拟环境并注册 `recteon` 命令，PyPI wheel 已包含编译好的前端 Web UI 静态资源：

```bash
# 安装 pipx（若尚未安装）
# macOS: brew install pipx && pipx ensurepath
# Ubuntu/Debian: sudo apt install pipx && pipx ensurepath

pipx install recteon
recteon --version

# 启动服务（默认监听 http://127.0.0.1:8080）
recteon serve

# 允许局域网/外部访问
recteon serve --host 0.0.0.0 --port 8080
```

若不使用 `pipx`，可在独立虚拟环境中用 `pip install recteon` 安装。

### 方式二：Docker Compose / GHCR 镜像（服务器与生产推荐）

`.github/workflows/docker-publish.yml` 按组件 tag 分别构建并推送多架构（`linux/amd64,linux/arm64`）镜像到 GHCR，与各组件包仓库版本号严格一致：

- 主程序镜像：`ghcr.io/randomgitsrc/recteon:<recteon-version>`（由 `v*` tag 触发，与 PyPI `recteon` 同号，对应 `RECTEON_IMAGE_TAG`）
- MCP Server 镜像：`ghcr.io/randomgitsrc/recteon-mcp:<mcp-version>`（由 `mcp-v*` tag 触发，与 npm `@recteon/mcp-server` 同号，对应 `MCP_IMAGE_TAG`）

> 请从 [GitHub Releases](https://github.com/randomgitsrc/recteon/releases) 或 [`VERSIONS.json`](../../VERSIONS.json) 查看最新 `recteon` 与 `mcp_server` 版本号并显式指定拉取（tag 发布不会产生 `latest` 标签）。

**Docker Compose 一键启动（主程序 + MCP Server）：**

```bash
git clone https://github.com/randomgitsrc/recteon.git
cd recteon

# 本地 / 局域网自托管栈（Recteon :8080 + MCP Server :33333）
docker compose up -d

# 生产云栈（Caddy 自动 HTTPS + Recteon + MCP + 可选 Litestream R2 备份）
bash scripts/init-cloud-env.sh
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud up -d
```

**单容器快速运行或本地构建：**

```bash
# 直接运行预构建镜像（将 <version> 替换为 Releases 中的具体版本）
docker run -d -p 8080:8080 -v recteon-data:/data ghcr.io/randomgitsrc/recteon:<version>

# 或在仓库根目录基于统一多阶段 Dockerfile 本地构建
docker build -t recteon .
docker run -d -p 8080:8080 -v recteon-data:/data recteon
```

> 根目录 `Dockerfile` 为唯一构建入口，根目录 `docker-compose.yml` 与 `deploy/docker-compose.cloud.yml` 均已对齐该多阶段构建入口、`/health` 探活与日志轮转策略。

### 方式三：从源码安装（二次开发或离线构建）

源码安装需要**先构建前端并复制到后端静态目录**，否则打开 Web 页面会缺少前端资源：

```bash
# 1. 克隆仓库
git clone https://github.com/randomgitsrc/recteon.git
cd recteon

# 2. 构建前端并写入 backend/recteon/static/
cd frontend
npm ci
npm run build
cd ..
mkdir -p backend/recteon/static
cp -r frontend/dist/* backend/recteon/static/

# 3. 创建隔离虚拟环境并安装后端
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -c backend/requirements.lock -e ./backend

# 4. 验证并启动
recteon --version
recteon serve
```

### 方式四：裸机系统服务（systemd / launchd + 反向代理）

如果不使用 Docker，可通过 `recteon service` 将主程序注册为系统服务（支持 Linux `systemd` 与 macOS `launchd`）：

```bash
# Linux 系统级服务（需要 sudo）
sudo recteon service install --base-url https://yourdomain.com

# 或用户级服务（Linux / macOS，无需 sudo）
recteon service install --user --base-url https://yourdomain.com

# 常用管理命令
recteon service status
recteon service start
recteon service stop
recteon service uninstall
```

> `--base-url` 用于告知 Recteon 外部访问域名，确保生成的分享链接与回调地址指向 `https://yourdomain.com` 而非 `http://127.0.0.1:8080`。

**Nginx 反向代理参考配置：**

```nginx
server {
    listen 80;
    server_name hub.recteon.com;
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name hub.recteon.com;

    ssl_certificate /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection 'upgrade';
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_cache_bypass $http_upgrade;
    }
}
```

---

## 配置说明

### 环境变量

完整字段定义与默认值以 [`backend/recteon/config.py`](../../backend/recteon/config.py) 为权威真相源（云端模板见 [`deploy/.env.cloud.example`](../../deploy/.env.cloud.example)）。嵌套配置使用双下划线 `__` 分隔（如 `storage.data_dir` → `RECTEON_STORAGE__DATA_DIR`）。常用项如下：

| 变量 | 说明 | 示例 |
|------|------|------|
| `RECTEON_MODE` | 运行模式（`self-hosted` / `cloud`；`cloud` 强制关闭匿名写入） | `cloud` |
| `RECTEON_SERVER__HOST` | 服务绑定地址（默认仅本机 `127.0.0.1`，对外暴露设为 `0.0.0.0`） | `0.0.0.0` |
| `RECTEON_SERVER__PORT` | 服务监听端口 | `8080` |
| `RECTEON_SERVER__BASE_URL` | 外部访问 URL（反向代理或自定义端口时必填） | `https://hub.recteon.com` |
| `RECTEON_SERVER__API_KEY` | 全局主 API 密钥（可选） | `your-secret-key` |
| `RECTEON_SERVER__CORS_ORIGINS` | CORS 允许来源列表 | `["https://hub.recteon.com","https://recteon.com"]` |
| `RECTEON_STORAGE__DATA_DIR` | 文件存储目录 | `/var/recteon/data` |
| `RECTEON_STORAGE__DB_PATH` | SQLite 数据库路径 | `/var/recteon/recteon.db` |
| `RECTEON_STORAGE__ALLOWED_PATHS` | 允许后端读取的本地路径白名单 | `["/data/docs"]` |
| `RECTEON_AUTH__SECRET_KEY` | JWT 签名密钥（空则自动生成并持久化） | `your-32byte-hex` |
| `RECTEON_AUTH__ALLOW_REGISTRATION` | 是否允许新用户注册 | `false` |
| `RECTEON_AUTH__ALLOW_ANONYMOUS_CREATE` | 是否允许匿名创建条目 | `false` |
| `RECTEON_LIMITS__MAX_FILE_SIZE` | 单文件大小上限（字节，默认值见 `config.py`） | `20971520` |
| `RECTEON_CLEANUP__INTERVAL_SECONDS` | 过期清理周期（秒，`0` 表示禁用） | `3600` |
| `RECTEON_REMOTE__URL` | Remote CLI 目标服务端地址 | `https://hub.recteon.com` |
| `RECTEON_REMOTE__API_KEY` | Remote CLI 使用的 `rc_live_` API Key | `rc_live_your-key` |

### 配置文件（`~/.recteon/config.yaml`）

```yaml
server:
  host: 127.0.0.1
  port: 8080
  base_url: https://hub.recteon.com
storage:
  data_dir: /var/recteon/data
  db_path: /var/recteon/recteon.db
auth:
  allow_registration: true
  allow_anonymous_create: true
remote:
  url: https://hub.recteon.com
  api_key: rc_live_your-api-key
  timeout: 30
  verify_ssl: true
```

- `remote.url` 设置后，CLI 自动切换为远程模式；支持 `remote.api_key`（`rc_live_` 前缀）或 `recteon login` 获取的 `remote.token`。

### `.env` 文件（适合 Docker / 临时启动）

云端可直接运行 `bash scripts/init-cloud-env.sh` 基于 `deploy/.env.cloud.example` 生成强随机密钥配置；本地临时启动也可将变量写入 `.env` 后通过 `set -a && source .env && set +a && recteon serve` 加载。

---

## MCP Server 部署

MCP Server 让 AI Agent（Claude Code、Cursor、OpenCode、Gemini、ChatGPT 等）通过 Streamable HTTP 协议发布并读回 Recteon 内容。

### 方式一：npm 原生运行（个人本机 `local` 模式推荐）

```bash
npm install -g @recteon/mcp-server     # 或按需执行：npx -y recteon-mcp

# 1. 在 Recteon 端生成个人 API Key（或通过 Web UI Settings -> API Keys 创建）
recteon apikey create "My Agent"

# 2. 配置并启动 MCP Server
recteon-mcp config set recteon.url http://127.0.0.1:8080
recteon-mcp config set recteon.public_url http://127.0.0.1:8080
recteon-mcp config set server.mode local
recteon-mcp serve                      # http://127.0.0.1:33333/mcp
```

### 方式二：Docker Compose（服务器 / 团队 `remote` 模式推荐）

```bash
git clone https://github.com/randomgitsrc/recteon.git
cd recteon
docker compose up -d                   # 同时拉起 recteon (:8080) 与 mcp-server (:33333)
```

### 配置 AI Agent 客户端

**Claude Code：**

```bash
claude mcp add recteon --transport http http://localhost:33333/mcp \
  --header "Authorization: Bearer rc_live_your_api_key_here"
```

**Cursor / 其他支持 Streamable HTTP 的客户端：**

```json
{
  "recteon": {
    "url": "http://localhost:33333/mcp",
    "headers": {
      "Authorization": "Bearer rc_live_your_api_key_here"
    }
  }
}
```

### MCP Server 常用环境变量

完整配置项与优先级规则见 [`packages/mcp-server/README.md`](../../packages/mcp-server/README.md)：

| 变量 | 说明 |
|------|------|
| `RECTEON_URL` | **必填**，MCP Server 访问 Recteon 后端的内部地址 |
| `RECTEON_PUBLIC_URL` | **必填**，返回给人类浏览器的公开地址 |
| `MCP_PORT` / `MCP_HOST` | MCP Server 监听端口与绑定地址 |
| `MCP_MODE` | `remote`（默认）或 `local` |
| `MCP_CORS_ORIGINS` | CORS 允许来源（逗号分隔） |
| `MCP_LOG_LEVEL` | 日志级别（`debug` / `info` / `warn` / `error`） |
| `MCP_OAUTH_ENABLED` | 启用远程多用户 OAuth 2.1 模式（需配合 `RECTEON_API_KEY` 服务内省密钥，详见 [oauth-deployment.md](./oauth-deployment.md)） |

---

## 使用教程

### 一、命令行（CLI）使用

#### 1. 创建条目

```bash
# 从单个文件创建
recteon create script.py -s "Python脚本" -t python

# 从多个文件创建
recteon create src/*.py README.md -s "Python项目" -t python -t project

# 从目录创建（递归）
recteon create ./docs -s "文档集合" -t docs

# 从标准输入创建
echo "console.log('hello')" | recteon create -s "JS代码" --from-stdin

# 指定自定义 slug
recteon create report.md -s "月度报告" --slug monthly-report-2024

# 使用自定义域名（适用于反向代理场景）
recteon create report.md -s "月度报告" --base-url https://example.com
# 输出: URL: https://example.com/monthly-report-2024
```

**注意**：`--base-url` 用于指定外部访问域名，当你使用反向代理（如 Nginx、Cloudflare Tunnel）时，
创建条目返回的 URL 会使用这个域名而不是默认的 `http://127.0.0.1:8080`。

#### 2. 查看条目

```bash
# 查看详情
recteon get monthly-report-2024

# 以 JSON 格式输出
recteon get monthly-report-2024 --format json
```

#### 3. 列出入库

```bash
# 基本列表
recteon list

# 分页
recteon list --page 2 --per-page 50

# 搜索
recteon list -q "python function"

# 按标签过滤
recteon list -t python -t cli

# 组合查询
recteon list -q "api" -t python --page 1 --per-page 10
```

#### 4. 删除条目

```bash
# 删除（会要求确认）
recteon delete monthly-report-2024

# 强制删除（无需确认）
recteon delete monthly-report-2024 --force
```

#### 5. 用户管理

```bash
# 创建用户（提示输入密码）
recteon user create <username>

# 列出所有用户
recteon user list

# 提升为管理员
recteon user promote <username>

# 降级管理员
recteon user demote <username>

# 登录远程服务器（获取 JWT token）
recteon login --remote-url https://hub.recteon.com --username <user>
```

#### 6. API Key 管理（v0.1.26+）

```bash
# 创建 API Key
recteon apikey create "CI Bot"

# 带过期时间
recteon apikey create "Temp Key" --expires 30d

# 列出所有 API Key
recteon apikey list

# 撤销 API Key
recteon apikey revoke <key_id>

# 清理过期 Key
recteon apikey cleanup
```

**API Key 说明**：
- 格式：`rc_live_` 前缀 + 24 字符 token
- 用户级 API Key = JWT 等价权限（正常所有权检查）
- 全局 API Key (`RECTEON_SERVER__API_KEY`) 创建 ownerless 条目
- 每用户最多 10 个活跃 Key
- 支持过期时间：7d、30d、90d、永不

#### 7. Remote CLI 模式（v0.1.25+）

Remote CLI 模式允许你从其他机器通过 CLI 连接远程 Recteon 服务端：

```bash
# 配置远程服务端（方式1：Config 文件）
recteon config set remote.url https://hub.recteon.com
recteon config set remote.api_key sk-your-api-key

# 配置远程服务端（方式2：环境变量）
export RECTEON_REMOTE__URL=https://hub.recteon.com
export RECTEON_REMOTE__API_KEY=sk-your-api-key

# 配置远程服务端（方式3：命令行参数）
recteon create file.txt -s "My code" --remote-url https://hub.recteon.com

# 所有 CLI 命令在配置后自动使用远程模式
recteon create file.txt -s "Test"           # 上传到远程服务端
recteon list                                 # 列出远程条目
recteon get my-entry                         # 获取远程条目详情
recteon delete my-entry                      # 删除远程条目

# 临时使用本地模式（覆盖远程配置）
recteon create file.txt -s "Local only" --remote-url ""
```

**Remote CLI 限制**：
- 仅支持文本文件（二进制文件会被跳过）
- 不支持 `local_path` 模式（无法访问服务端本地文件）
- 目录扫描在客户端完成，然后上传文件内容

### 二、Web 界面使用

启动服务后，通过浏览器访问 `http://localhost:8080`（或配置的地址）。

#### 1. 首页 - 条目列表

- 查看所有条目卡片
- 使用搜索框搜索内容
- 点击标签过滤
- 分页导航

#### 2. 条目详情页

- **代码文件**：语法高亮、行号、复制按钮、换行切换
- **Markdown**：渲染后的文档、目录导航
- **多文件**：左侧文件树点击切换
- **移动端**：底部工具栏操作（复制、下载、主题切换）

#### 3. 主题切换

- 点击右上角主题按钮切换深色/浅色模式
- 自动保存偏好到本地存储

### 三、API 使用

```bash
# 创建条目
curl -X POST http://localhost:8080/api/v1/entries \
  -H "Content-Type: application/json" \
  -d '{
    "summary": "Test Entry",
    "files": [{"filename": "test.py", "content": "print(1)"}]
  }'

# 创建私有条目（需 JWT）
curl -X POST http://localhost:8080/api/v1/entries \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <jwt>" \
  -d '{"summary": "Private", "is_public": false, "files": [...]}'

# 使用 API Key 创建条目
curl -X POST http://localhost:8080/api/v1/entries \
  -H "Content-Type: application/json" \
  -H "X-API-Key: rc_live_your-key" \
  -d '{"summary": "Via API Key", "files": [...]}'

# 获取条目列表
curl http://localhost:8080/api/v1/entries

# 筛选自己的条目
curl -H "Authorization: Bearer <jwt>" \
  "http://localhost:8080/api/v1/entries?owner=me"

# 搜索
curl "http://localhost:8080/api/v1/entries?q=python"

# 用户注册
curl -X POST http://localhost:8080/api/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username": "user1", "password": "pass123"}'

# 用户登录
curl -X POST http://localhost:8080/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "user1", "password": "pass123"}'

# 创建 API Key（需 JWT）
curl -X POST http://localhost:8080/api/v1/apikeys \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <jwt>" \
  -d '{"name": "CI Bot", "expires_in": "30d"}'

# 列出 API Key
curl -H "Authorization: Bearer <jwt>" \
  http://localhost:8080/api/v1/apikeys

# 删除条目
curl -X DELETE http://localhost:8080/api/v1/entries/{slug}
```

---

## 卸载清理

### 方式一：pip 卸载（如果是 pip 安装）

```bash
# 1. 停止服务
pkill -f "recteon serve"

# 2. 卸载包
pip uninstall recteon -y

# 3. 清理数据（可选）
rm -rf ~/.recteon
```

### 方式二：源码卸载

```bash
# 1. 停止服务
pkill -f "recteon serve"

# 2. 退出虚拟环境
deactivate

# 3. 删除项目目录
cd ..
rm -rf peek

# 4. 清理数据（可选）
rm -rf ~/.recteon
# 或如果自定义了数据目录
rm -rf /var/recteon
```

### 方式三：系统服务卸载（推荐）

如果你使用 `recteon service install` 安装的服务：

```bash
# 卸载系统服务
sudo recteon service uninstall

# 或卸载用户服务
recteon service uninstall --user

# 4. 卸载程序
pip uninstall recteon -y

# 5. 清理数据（可选）
rm -rf ~/.recteon
```

### 方式四：手动 systemd 服务卸载（旧方式）

### 清理内容清单

| 路径 | 内容 | 是否必须清理 |
|------|------|-------------|
| `~/.recteon/data/` | 上传的文件 | 可选 |
| `~/.recteon/recteon.db` | SQLite 数据库 | 可选 |
| 安装目录 | 程序文件 | 是 |
| 虚拟环境 | Python 依赖 | 是 |

---

## 故障排除

### 安装问题

#### 1. pip install 失败

```bash
# 错误：externally-managed-environment
# 解决方案：使用虚拟环境
python3 -m venv venv
source venv/bin/activate
pip install -e .
```

#### 2. 权限不足

```bash
# 安装到用户目录
pip install --user -e .

# 或使用虚拟环境（推荐）
```

### 启动问题

#### 1. 端口被占用

```bash
# 错误：Address already in use
# 解决方案：更换端口
recteon serve --port 8081

# 或查找并停止占用进程
lsof -i :8080
kill -9 <PID>
```

#### 2. 权限拒绝

```bash
# 低端口需要 root（不推荐）
# 推荐：使用 Nginx 反向代理到 80/443
```

### 使用问题

#### 1. 前端白屏/404

```bash
# 确认静态文件存在
ls backend/recteon/static/index.html

# 重新构建前端
cd frontend
npm run build
cp -r dist ../backend/recteon/static
```

#### 2. API 返回 500

```bash
# 查看日志
recteon serve  # 前台运行查看报错

# 检查数据库权限
ls -la ~/.recteon/recteon.db
```

### 数据备份

```bash
# 备份数据和数据库
cp -r ~/.recteon /backup/peek-backup-$(date +%Y%m%d)

# 恢复
cp -r /backup/peek-backup-xxx ~/.recteon
```

---

---

## Cloud 生产就绪部署方案与外部资源治理

本节定义官方公共云与生产等价部署的可执行方案、外部资源需求清单，以及**研发验收**与**正式公网上线**的职责边界。

### 1. 可执行部署步骤（`hub.recteon.com` 单体栈）

```bash
# 1. 生成生产环境变量文件（权限 0600，自动生成 32 字节高熵密钥）
bash scripts/init-cloud-env.sh

# 2. 按下表补齐外部凭证（GitHub/Google OAuth、MCP_INTROSPECTION_API_KEY、可选 Cloudflare R2）后启动核心栈
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud up -d

# 3. 启用 Litestream + Cloudflare R2 连续 WAL 备份（推荐生产启用）
docker compose -f deploy/docker-compose.cloud.yml --env-file deploy/.env.cloud --profile backup up -d

# 4. 执行上线后公开冒烟校验（支持传入自定义域名或隔离测试地址）
bash scripts/smoke-cloud.sh https://hub.recteon.com https://recteon.com
```

### 2. 外部资源需求清单

正式公网上线前需由运维/项目负责人一次性准备以下不可替代的外部资源与授权：

| 类别 | 资源项 | 用途与配置位置 | 研发隔离阶段是否必需 |
|------|--------|----------------|----------------------|
| **计算与网络** | Linux VPS / 云主机（开放 `80`/`443`） | 运行 `deploy/docker-compose.cloud.yml`（Caddy + Recteon + MCP + Litestream） | 否（可用本地隔离环境替代） |
| **域名与 DNS** | `recteon.com` 与 `hub.recteon.com` A/AAAA/CNAME 记录 | 门户站（Cloudflare Pages）与主实例（VPS）解析 | 否 |
| **TLS 证书** | Caddy 自动 ACME（Let's Encrypt） | 支撑全站 `__Host-` Cookie（强制 `Secure`）与 HTTPS 传输 | 否（隔离测试可用本地 HTTPS/TestClient） |
| **第三方登录 OAuth** | GitHub OAuth App / Google OAuth 2.0 Client ID & Secret | `deploy/.env.cloud` 中 `RECTEON_AUTH__GITHUB_*` 与 `GOOGLE_*`（回调地址见模板） | 否（仅公网社交登录联调必需） |
| **异地连续备份** | Cloudflare R2 Bucket + Access Key / Secret | `deploy/.env.cloud` 与 `deploy/litestream.yml` 连续 SQLite WAL 备份 | 否（研发期用本地 `run_litestream_restore_drill` 验证） |
| **发布与镜像授权** | GHCR / PyPI（OIDC）/ npm Token | GitHub Actions 自动推送容器镜像与发版包 | 否（仅正式发版 Tag 阶段触发） |

### 3. 研发验收 vs 正式公网上线边界

- **研发验收（隔离 / 生产等价环境，可 100% 自主完成）**：
  - 后端 `/health`、`/api/v1/config/mode`、`RECTEON_MODE=cloud` 匿名写拦截、安全响应头与 OAuth 2.1 流程实测。
  - `Dockerfile`、`docker-compose.yml`、`deploy/docker-compose.cloud.yml`、`deploy/Caddyfile` 与 `scripts/smoke-cloud.sh` 配置一致性及语法校验。
  - 生产等价隔离栈全链路验证（`bash scripts/verify-cloud-stack.sh`）：不依赖真实公网域名、ACME TLS、第三方 OAuth 或 R2 凭证，真实构建并拉起官方 `deploy/docker-compose.cloud.yml` + `deploy/Caddyfile` + `recteon` + `mcp-server`，实测 `/health` 200/503 真实故障判定、`/metrics` 403、`/.well-known/oauth-protected-resource` 与 `/mcp` OAuth 内省联调。
  - 备份/合并恢复（`replace` / `merge`）与本地 Litestream 恢复演练（含 `PRAGMA integrity_check` 与 `foreign_key_check`）。
  - 全量 CI 门禁（后端 pytest、前端 `vue-tsc`/build/Vitest、MCP 单测、Forge 协议与卫生检查）。
- **正式公网上线待执行事项（必须由人工在真实公网与第三方平台完成，严禁以本地模拟冒充）**：
  1. 在目标 VPS 上配置域名 DNS 解析并确认 Caddy 成功签发正式 TLS 证书。
  2. 在 GitHub / Google 开发者控制台登记正式回调 URL 并验证真实第三方 OAuth 登录闭环。
  3. 配置真实 Cloudflare R2 桶与凭证，启动 `--profile backup` 并验证一次真实远端 WAL 恢复。
  4. 对真实公网域名执行 `bash scripts/smoke-cloud.sh https://hub.recteon.com https://recteon.com` 确认全部 `PASS`。

### 4. 全链路请求体与超时限制（Full-Chain Limits）

| 层级 | 配置位置 | 默认限制与行为 |
|---|---|---|
| **反向代理** | `deploy/Caddyfile` | 默认不设显式 `request_body` 上限，流式转发至上游 |
| **MCP 服务** | `packages/mcp-server/src/server.ts`（`MCP_JSON_BODY_LIMIT`） | `POST /mcp` 默认 `10mb`；严格在 Origin 校验（403）与认证（401）通过后才解析 JSON；超限返回结构化 JSON `413`（`PAYLOAD_TOO_LARGE`），不泄露 HTML/堆栈 |
| **MCP → 后端客户端** | `packages/mcp-server/src/client.ts` | 使用 `AbortController` 控制下游请求超时（后端 HTTP 请求 `30s` / `30000ms`，见 `src/client.ts:629`；OAuth 元数据探测 `3s`） |
| **FastAPI 后端** | `POST /api/v1/entries` / `POST /api/v1/entries/{slug}/files` | 单条目默认 `max_entry_files=50`、`max_entry_size=100 MB`；二进制及多文件嵌套目录请使用 multipart 接口或 `<publicUrl>/<slug>?action=upload` |

## 获取帮助

- **CLI 帮助**: `recteon --help` 或 `peek <command> --help`
- **API 文档**: 启动服务后访问 `http://localhost:8080/docs`
- **项目主页**: https://github.com/randomgitsrc/recteon
