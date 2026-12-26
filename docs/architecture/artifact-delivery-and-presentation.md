# 数字成果的交付语义、呈现边界与跨端消费架构

本文档定义 Recteon 在**数字成果（Digital Artifacts）**从生产、传输、存储、浏览器呈现到离线消费全链路中的架构边界与设计裁决。具体限额、MIME 映射、CSP 指令及实现细节均以仓库源码为唯一事实源。

## 1. 四层交付语义（Four Delivery Semantics）

Recteon 将文件处理严格拆分为四个正交语义层，避免“为了文本预览而破坏原始字节”或“为了页面渲染而放宽隔离边界”：

1. **原始字节传输（Raw Byte Transport）**
   - **目标**：任意文件（UTF-8、CRLF、GBK/Shift-JIS 等非 UTF-8 文本、图片、ZIP、PDF、二进制产物）从客户端到落盘再到下载保持 **SHA-256 逐字节一致**。
   - **判定规则**：采用全缓冲区 NUL 字节检测 + 严格 UTF-8 解码校验，不依赖前 N 字节抽样，也不在上传或下载链路执行隐式转码或换行符归一化。
   - **目录扫描安全与一致性**：CLI 本地模式（`FileService.scan_directory`）与远程上传模式（`cli._scan_directory_local`）遵循统一扫描策略——拒绝符号链接文件、符号链接目录（`followlinks=False`）以及硬链接（`st_nlink > 1`），并在跳过任何文件或目录时向 `stderr` 显式输出跳过清单与原因。
   - **权威实现**：
     - CLI 本地/远程发布：[`backend/recteon/cli/__init__.py`](../../backend/recteon/cli/__init__.py)、[`backend/recteon/services/file_service.py`](../../backend/recteon/services/file_service.py)
     - Local MCP 批量文件发布：[`packages/mcp-server/src/tools/publishFiles.ts`](../../packages/mcp-server/src/tools/publishFiles.ts)
     - 原始字节下载端点（`/api/v1/entries/{slug}/files/{id}`）：[`backend/recteon/api/files.py`](../../backend/recteon/api/files.py)
     - 前端单文件下载（同源凭据拉取原始字节而非回拼内存文本）：[`frontend/src/composables/useEntryDetailComputed.ts`](../../frontend/src/composables/useEntryDetailComputed.ts)

2. **元数据与文本索引（Metadata & Content Indexing）**
   - **目标**：为 Web 代码高亮、Markdown/CSV/JSON 渲染与全文检索提供结构化文本视图，同时显式区分非 UTF-8 / 二进制文件。
   - **约束**：非 UTF-8 或含 NUL 字节的文件标记为 `is_binary=True`，保留磁盘原始字节，不通过替换字符（`U+FFFD`）污染文本内容视图或全文索引；静态文本/JSON MIME 显式附带 `charset=utf-8`。
   - **权威实现**：[`backend/recteon/api/files.py`](../../backend/recteon/api/files.py)、[`backend/recteon/services/entry_service.py`](../../backend/recteon/services/entry_service.py)

3. **浏览器沙箱呈现（Browser Sandboxed Presentation）**
   - **目标**：在不放松不透明源隔离的前提下，让多文件 HTML 成果、Markdown 文档、图片及非图片二进制文件在浏览器中具备可用、诚实的呈现体验。
   - **核心能力**：
     - 基于当前页面引用图的按需资源注入（`?inject=auto`）、HTML 渲染预览与源码视图切换、服务端可信诊断接口（`/render-report`）、图片加载前体积门控、非图片二进制文件信息与原样下载卡片（[`frontend/src/components/BinaryFileCard.vue`](../../frontend/src/components/BinaryFileCard.vue)）、Markdown 根相对路径解析（[`frontend/src/utils/path-map.ts`](../../frontend/src/utils/path-map.ts)）、移动端私密条目分享入口（[`frontend/src/components/EntryDetailMobileBar.vue`](../../frontend/src/components/EntryDetailMobileBar.vue)）。
   - **权威实现**：[`backend/recteon/services/html_render_service.py`](../../backend/recteon/services/html_render_service.py)、[`frontend/src/components/HtmlViewer.vue`](../../frontend/src/components/HtmlViewer.vue)

4. **完整归档导出（Archive Export）**
   - **目标**：打包下载（`/api/v1/entries/{slug}/download`）提供完整、可验证的离线成果包。
   - **完整性守卫**：若数据库索引的任意文件在磁盘缺失，ZIP 导出显式返回服务端错误而非静默丢弃文件；CLI 目录扫描遇到不可读或跳过文件时向 `stderr` 明确报告。
   - **权威实现**：[`backend/recteon/api/entries.py`](../../backend/recteon/api/entries.py)

---

## 2. 通道能力矩阵（Channel Capability Matrix）

| 通道 | 原始字节保真 | 目录 / 多文件批量发布 | 鉴权与分享链接边界 | 适用场景 |
| --- | --- | --- | --- | --- |
| **CLI (`recteon publish`)** | 逐字节保真（含非 UTF-8 / CRLF / 二进制） | 支持目录递归与统一安全过滤/显式跳过报告 | 读取本地配置凭据；自托管监听 `0.0.0.0`/`::` 时自动归一为本机可访问预览地址 | 本地开发、CI/CD、具备 Shell 环境的本地 Agent |
| **Local MCP (`publish_files` / `create_entry` / `get_entry`)** | `publish_files` 逐字节保真；`create_entry` 支持文本与 base64 二进制 | `publish_files` 支持本地文件路径批量读取 | `get_entry` 仅对配置的内部服务地址（`recteon.url`）与可信公共地址（`recteon.public_url`）发送实例凭据，保留 `?share=<token>` 语义，严格隔离第三方域名 | 桌面端 / IDE / 本地 CLI Agent |
| **Remote MCP (HTTP/SSE)** | 文本与显式 base64 载荷 | 支持单次调用多文件数组 | OAuth / API Key 鉴权；受限于远程协议载荷上限，不直接访问宿主机文件系统 | 云端对话式 Agent、无本地 Shell 的托管客户端 |
| **Web UI** | 原样下载单文件与完整 ZIP | 支持 Web 表单发布与多文件浏览 | Cookie 会话 + `?share=<token>` 分享访问；移动端与桌面端一致支持私密分享管理 | 人类浏览、审阅、分享与下载消费 |

权威实现参考：[`packages/mcp-server/src/lib/entryRef.ts`](../../packages/mcp-server/src/lib/entryRef.ts)、[`packages/mcp-server/src/tools/getEntry.ts`](../../packages/mcp-server/src/tools/getEntry.ts)、[`backend/recteon/config.py`](../../backend/recteon/config.py)、[`backend/recteon/main.py`](../../backend/recteon/main.py)。

---

## 3. 多文件 HTML 的安全隔离与呈现边界

### 3.1 不可放松的安全底线

多文件 HTML 属于不可信用户内容，必须与 Recteon 主站会话完全隔离：

- `<iframe>` 始终固定为 `sandbox="allow-scripts allow-forms"`，**严禁**添加 `allow-same-origin`。
- 服务端渲染响应（`/api/v1/entries/{slug}/files/{id}/render`）附带严格 `RENDER_CSP`（`sandbox allow-scripts allow-forms`、`form-action 'none'`、`base-uri 'none'`、`object-src 'none'`、`frame-ancestors 'self'`）。
- 父页面仅接收 `event.source === iframe.contentWindow` 且 `event.origin === 'null'` 的受控导航事件（`recteon:navigate-file`），且目标文件必须命中当前条目的已知 `siblingFileIds`。
- **服务端可信诊断**：前端注入跳过横幅只从同源服务端接口 `GET /api/v1/entries/{slug}/files/{id}/render-report` 拉取权威结果，**绝不**采信来自沙箱 iframe 的 `postMessage` 诊断伪造消息。

### 3.2 按引用图驱动的资源解析与原生能力支持

在不放宽沙箱隔离的前提下，服务端渲染管线（[`backend/recteon/services/html_render_service.py`](../../backend/recteon/services/html_render_service.py)）以**当前活动 HTML 页面的实际引用图**为准（`?inject=auto`），不再盲目打包无关兄弟文件或将未引用的 CSS/JS 兜底注入页面，避免多页站点出现跨页样式/脚本污染及无关文件挤占注入预算：

1. **路径归一化与同名消歧**：基于当前 HTML 所在目录解析相对路径（`./`、`../`）及条目根相对路径（`/shared/...`）；不同目录存在同名文件（如 `js/app.js` 与 `pages/app.js`）时严格按规范路径匹配，禁止通过模糊 basename 误绑定。
2. **静态资源内联**：按引用解析 `<link rel="stylesheet">`（含传递 `@import` 与 `url(...)`）、经典 `<script src>`、媒体 `src`/`srcset`、favicon 与内联 `style="url(...)"`。
3. **ES Modules 支持**：通过生成 `<script type="importmap">`，将本地相对/根相对模块导入（含传递依赖与静态字符串字面量动态 `import('...')`）递归重写为 `recteon-mod:<canonical-path>` 裸说明符并映射到 `data:text/javascript;base64,...`，使 `<script type="module">` 在 `null` 源 iframe 中可原生执行。
4. **只读内存数据桥（Virtual Asset Bridge）**：当页面脚本使用 `fetch`、`new Request(...)` 或 `XMLHttpRequest` 时，按脚本中可静态发现的路径引用注入只读内存虚拟资源表，使 `fetch('./data/metrics.json')` 与 `fetch(new Request('./data/metrics.json'))` 等只读数据加载在不透明源中均可返回 200；未被当前页面引用的附属文件不消耗预算。
5. **同条目 HTML 页面跳转**：拦截指向同条目其他 HTML 文件的 `<a href>` 点击，通过 `recteon:navigate-file` 通知父级 `HtmlViewer` 切换活动文件。
6. **可见降级反馈**：当页面引用的资源因单文件体积、二进制上限、数量或总预算被跳过时，前端通过 `/render-report` 展示明确横幅，并提供一键下载完整 ZIP 压缩包的逃生通道。

### 3.3 动态资源发现边界与明确非目标

- **静态可发现边界**：`?inject=auto` 与虚拟数据桥能够发现 HTML 标签、CSS 规则、ES 模块导入以及脚本中的字面量相对/根相对资源路径；对于完全由运行时表达式拼接（例如 `fetch('/data/' + dynamicVar + '.json')`）生成的不可预测路径，或运行时动态创建的嵌套 `<iframe>`、Web Worker 外部脚本，服务端无法在静态阶段保证预注入，此时用户可通过顶部提示与完整 ZIP 下载在本地离线完整打开。
- **非目标**：不支持需要同源 Cookie、IndexedDB、Service Worker 或动态服务端路由的完整 Web 应用托管；超出单文件或总注入预算的超大资源自动跳过并在界面显式告知，不牺牲主站响应稳定性。

---

## 4. 云端 Agent 原生文件交付的实证裁决

针对“纯云端 Agent（无本地文件系统与出站 Shell）能否绕过上下文传递，直接向远程 Recteon MCP 交付大体积或二进制文件”这一问题，基于公开规范与平台能力的实证调研结论如下：

| 机制 / 平台 | 实际能力与约束 | 证据来源 |
| --- | --- | --- |
| **OpenAI Plugins / ChatGPT Apps SDK (`_meta["openai/fileParams"]`)** | 官方支持将**用户上传或选中的文件**通过临时签名下载链接传递给工具；模型沙箱自生成文件（`/mnt/data/...`）的原生转发机制未形成稳定公开契约。 | [OpenAI Apps SDK Reference](https://developers.openai.com/plugins/reference)、[ChatGPT UI Guide](https://developers.openai.com/plugins/build/chatgpt-ui) |
| **MCP Files Extension (`io.modelcontextprotocol/files`)** | 仍处于实验性草案仓库阶段，尚未成为正式通过的 MCP SEP，缺乏参考实现与主流生产客户端验证支持。 | [experimental-ext-file-uploads Draft](https://github.com/modelcontextprotocol/experimental-ext-file-uploads/blob/main/specification/draft/file-uploads.md) |
| **LiteLLM Artifacts (`litellm_publish_files`)** | 网关侧定制的两步预留 + multipart 上传方案，强依赖共享 Redis 且限定窄小的总字节与文件类型范围，不具通用协议可移植性。 | [LiteLLM Artifacts Docs](https://docs.litellm.ai/docs/artifacts/files) |
| **Presigned HTTP Upload（如 `here.now` 范式）** | 依赖 Agent 所在运行时具备出站 HTTP / Shell 能力，适用于本地或带网络沙箱的 Agent，无法解决纯远程 MCP-only 云端对话的传输限制。 | [Hermes Agent Issue #378](https://github.com/NousResearch/hermes-agent/issues/378) |

### 架构裁决

基于**实际平台能力、用户价值与真实验证结果**（不设机械的客户端数量门槛，也不绑定尚未稳定的实验协议）：

1. **不将 Recteon 核心 Remote MCP 契约绑定到实验性文件扩展或未公开平台私有字段**，避免维护无法端到端验证的死代码路径。
2. **双轨分工**：
   - 具备本地文件或 Shell 能力的 Agent（本地 IDE、CLI、桌面 Agent）：统一使用逐字节保真的 CLI `recteon publish` 或 Local MCP `publish_files`。
   - 纯远程 MCP 云端 Agent：继续使用稳定的 `create_entry`（UTF-8 文本 + 显式 base64 二进制）与受可信源保护的 `get_entry`。
3. **演进条件**：待 MCP 官方 SEP 或主流云端平台提供可真实验证、覆盖模型产出文件的稳定文件句柄协议后，再以独立能力扩展接入，无需破坏现有四层交付模型。
