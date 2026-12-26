# Recteon 改进事项目标文档

> 创建：2026-06-09
> 用途：汇总评审发现的待改进事项，按优先级跟踪
> 版本真相源：见根目录 `VERSIONS.json`（<!-- contract: G11-C6 --> 当前版本以 `VERSIONS.json` 为唯一真相源；下文已完成项中的 `v0.x` / `mcp-v0.x` 为历史里程碑标签，不代表当前版本号）

---

## 优先级总览

| # | 事项 | 类别 | 优先级 | 状态 |
|---|------|------|--------|------|
| 1 | UI 重构验收必须包含视觉级验证（Playwright 截图） | 流程/质量 | 🔴 立即 | ✅ 已实践(T028) |
| 2 | 冷打开链接体验打磨（加载速度/移动端/元信息一眼清） | 产品/体验 | 🔴 立即 | ✅ v0.10.0(T031) |
| 3 | entry 读取路径埋点（谁在读、读频率、是否非创建者） | 产品/探针 | 🔴 立即 | ✅ v0.4.0(T032) |
| 4 | `verify_share_token` 的 `compare_digest` 永真，误导维护者 | 安全意图噪音 | 🟡 中期 | ✅ v0.4.0(T033) |
| 5 | `max_views` 语义模糊（"最多发 N 个" vs "最多看 N 次"） | 产品语义 | 🟡 中期 | ✅ v0.4.0(T033) |
| 6 | 发布通道统一到 CI（本地 publish 降级为验证） | 流程/CI | 🟡 中期 | ✅ 已完成（G3/G11-C6：`Makefile` `publish` / `publish-test` / `publish-npm` 仅本地校验/dry-run，不上传） |
| 7 | `MAX_SHARES` 查询用 `text()` SQL 与同文件 ORM 风格不一致 + `entry.id` type safety | 代码风格 | 🔵 长期 | ✅ v0.6.3(T054) |
| 8 | `entry_shares` 表无独立 migration，靠 `create_all()` | 运维 | 🔵 长期 | ✅ v0.6.3(T054) |
| 9 | share cookie 用 `entry_id` 命名，外部可枚举推断 entry 总量 | 信息泄露（低危） | 🔵 长期 | ✅ v0.4.0(T033) |
| 10 | SQLite 并发写边界文档化（含 share `view_count` 串行化瓶颈） | 架构/文档 | 🔴 立即 | ✅ docs/architecture/sqlite-concurrency.md（2026-07-21 f6d6730d，自托管运行预期 + 升级路径） |
| 10b | entry 生命周期管理：过期→归档+可续命+可配置保留期 | 产品/架构 | 🟠 近期 | ✅ v0.5.4(T048) |
| 15b | 图表源码自动清洗 + 移动端 header 滚动收缩 | 体验 | 🟠 近期 | ✅ v0.5.5(T049) |
| 21 | Agent /raw 端点自动发现（Content Negotiation + HTML 自描述） | 产品/Agent | 🔴 立即 | ✅ T053 |
| 22 | 后端 API 安全加固（默认 host + 限流 + passlib）+ 幂等 key + 代码风格 | 安全/产品 | 🔴 立即 | ✅ v0.6.3(T054) |
| 23 | Admin backup/export 命令 | 运维 | 🟠 近期 | ✅ v0.7.0(T055) |
| 24 | Prometheus /metrics 端点 | 可观测性 | 🟡 中期 | ✅ v0.8.0(T056) |
| 25 | UI/UX 重构（OverflowMenu + SharePanel） | 体验 | 🟠 近期 | ✅ v0.9.0(T058) |
| 26 | Markdown 扩展补全（KaTeX + Task List + Footnote + Sub/Sup） | 体验/功能 | 🟠 近期 | ✅ v0.9.3(T059) |
| 27 | 归档条目可见性策略修正 + 登录退出内容刷新 | 体验 | 🟠 近期 | ✅ v0.9.4(T060) |
| 28 | T032 探针数据回顾：entry_reads 数据分析，判断 Agent 读取行为 | 产品/探针 | 🔴 立即 | ✅ 复查（2026-08-28：MCP 匿名外部读取 5 条，私有经 share 读取 1 次，信号已出现→不降级；重活层仍冻结） |
| 29 | Entry 引用关系字段（references/referenced_by）+ 轻量语义标签（topic/kind） | 产品/Agent | 🟠 近期 | ⬜ roadmap（依赖 T061 结论） |
| 30 | P0-brief task_category 字段（🔧/🎯/🌱）+ 排期规则流程化 | 流程 | 🟠 近期 | ❌ 取消(T063) |
| 31 | P8 自检清单加 `make dev`（防止 venv 依赖未同步导致测试虚设） | 流程/纠错 | 🔴 立即 | ✅ 已改 |
| 32 | MCP updateEntry 设计理由文档（解释为何 MCP 不暴露更新能力） | 文档 | 🟠 近期 | ✅ 已写入 AGENTS.md |
| 33 | 渲染能力从"主动加新格式"降级为"被动维护 bug" | 决策 | 🟡 中期 | ✅ 已决策（写 AGENTS.md 即可，非 task） |
| 34 | recteon-mcp 官方 Docker 镜像（避免每次 npm install 40-60s） | 运维 | 🟡 中期 | ✅ 已完成（`packages/mcp-server/Dockerfile` + `docker-publish.yml`） |
| 35 | MCP type/mode 命名重构（type=transport, mode=read_mode，breaking change） | 架构 | 🔵 长期 | ⬜ 待择期 |
| 36 | Recteon 本身 Docker 部署支持（官方镜像 + docker-compose） | 运维 | 🟡 中期 | ✅ 已完成（`Dockerfile` + `docker-compose.yml` + `deploy/docker-compose.cloud.yml`） |
| 37 | MCP 部署场景完整矩阵文档（11 种场景） | 文档 | 🟡 中期 | ✅ 已完成（`packages/mcp-server/README.md` + `docs/guides/DEPLOYMENT.md` + `docs/guides/oauth-deployment.md`） |
| 11 | 嵌入式 iframe 分享 (`/embed/{slug}`) | 产品 | 🔵 长期 | ⏸️ 数据触发 |
| 12 | 版本化 / 时间契约 | 产品 | 🔵 长期 | ⏸️ 数据触发 |
| 13 | OG 预览卡片 | 产品 | 🔵 长期 | ⏸️ 数据触发 |
| 14 | StorageBackend 接口抽象 | 架构 | 🟡 中期 | ⬜ roadmap（依赖商业化决策） |
| 15 | publish_files 大目录扫描进度反馈 | 体验 | 🔵 长期 | 待办 |
| 38 | Code 内置搜索（匹配高亮 + 计数 + 跳转） | 体验 | 🟡 中期 | ❌ 取消（浏览器 Ctrl/F 够用，不做） |
| 39 | 非编码检测（GBK/BOM 嗅探，后端 decode 修正） | 体验/安全 | 🟡 中期 | ⬜ roadmap（当前 utf-8 only，等真实乱码场景触发） |
| 40 | 文件版本保留（覆盖+保留3版 + 并排查看） | 产品 | 🟡 中期 | ⬜ 依赖 T077 timeline MVP 验证 |
| 41 | 前端时间线视图（时间轴 UI + entry tag 标签） | 产品/体验 | 🟡 中期 | ⬜ 待重新想清楚（产品形态未定，不只是依赖 T077 数据模型） |
| 42 | Timeline 嵌套（project → 多条 timeline） | 产品 | 🔵 长期 | ⬜ 等单层 timeline 使用数据验证 |
| 43 | 行级 diff 高亮 | 产品 | 🔵 长期 | ⬜ 和 git 功能重叠，看需求强度 |
| 44 | 3D 模型查看器（Three.js） | 产品 | 🔵 长期 | ⏸️ 数据触发 |
| 45 | 地图/GeoJSON 查看器 | 产品 | 🔵 长期 | ⏸️ 数据触发 |
| 46 | 后端 `is_public` 默认值可配置化（`RECTEON_DEFAULTS__IS_PUBLIC` 环境变量） | 配置 | 🟢 长期 | ❌ 删除（需求弱，调用时传参即可覆盖） |
| 47 | 详情页侧边栏可拖拽调整宽度（file tree + TOC，最大宽度约束） | 体验 | 🟡 中期 | ✅ 已完成（T081，`useSidebarResize.ts`） |
| 48 | Team 可见性机制（团队内成员可见，不 public；design-note 已评审通过） | 产品/权限 | 🟠 近期 | ✅ done（TPV0095 → v0.22.0） |
| 49 | merge-restore 补齐新表/新字段导入（DEBT0006：stars/tombstones/teams/team_members/entries.team_id） | 运维/数据 | 🟡 中期 | ✅ 已解决（v0.1.0 T001 清偿 + G2/T004 表覆盖机械守卫，笔记 docs/archive/260903-DEBT0006-restore-merge-scope-drift.md） |
| 50 | E2E 用例可信治理（DEBT0007/0011/0012：CDP 下 18 例预存失败 + 两个死 spec + seed 时序缺条） | 测试/质量 | 🟠 近期 | ✅ 已完成（G3/T008–T010 修复并纳入 CI 全绿） |
| 51 | E2E 统一入口注册表 + CI E2E job（local/GHA 共用入口，输出用例数与耗时） | 流程/CI | 🟠 近期 | ✅ 已完成（`scripts/run-e2e-tests.sh` + CI `Playwright E2E`） |
| 52 | 本机 E2E 分片并行 + 硬等待剩余治理（分片策略与 CI 相反，本地自有 CPU 宜少 shard） | 测试/性能 | 🟡 中期 | ✅ 已完成（G3/T008–T010，移除硬等待并统一本地/CI 入口） |
| 53 | 净化正则双实现漂移（DEBT0004：后端 purify.py + MCP purify.ts 兜底） | 代码质量 | 🔵 长期 | ✅ 已完成（G11-C6：已移除 `packages/mcp-server/src/lib/purify.ts` 兜底正则，统一依赖后端 `?purify=true`） |
| 54 | agate BDD 补「测试副作用/环境还原」gate（DEBT0008） | 流程 | 🔵 长期 | 🗄️ 已归档（本仓已迁移至 Agateon Forge，见 `.agents/forge-install.json`；本仓侧 afterEach 清理已落地） |
| 55 | P1 补「人工体验路径」验收要求（DEBT0009：seed 后页面应有内容类隐性验收项） | 流程 | 🔵 长期 | 🗄️ 已归档（本仓已迁移至 Agateon Forge，见 `.agents/forge-install.json`；本仓侧 seed team 已落地） |
| 56 | 全屏模式链接 `/{slug}/f`（分享场景直入锁定纯内容视图） | 产品/分享 | 🟠 近期 | ✅ v0.25.0（TPV0099） |
| 57 | 主文件语义：多文件 entry 的"门面文件"可指定且持久化（README 优先 → `is_primary` 字段 + MCP `primary_path`） | 产品/数据模型 | 🟡 中期 | ✅ 已完成（G3/T005 已落地 `is_primary` 持久化与 MCP `primary_path`） |
| 58 | `/{slug}/f` 多文件时无法指定展示文件（`/f?file=` + 修清 query 坑） | 产品/URL 契约 | 🟡 中期 | ✅ 已解决（TPV0104 已迁移为 `?file=<id>` 并修复 query 清除，`useEntryDetailUrlSync.ts`） |
| 59 | 后端依赖漂移系统性加固：lockfile + 坏版本守卫 + dependabot（原 `.agents` T022） | 依赖治理/CI | 🟠 近期 | ✅ 已完成（`backend/requirements.lock` + `test_g2_dependency_lock.py` + G3/T009 `.github/dependabot.yml`） |
| 16 | SCOPE+ 影响范围决策矩阵 | 流程 | 🔵 长期 | 🗄️ 已归档（旧 agate 流程，已切换至 Forge） |
| 17 | BDD 验收条件可量化门槛 | 流程 | 🔵 长期 | 🗄️ 已归档（旧 agate 流程，已切换至 Forge） |
| 18 | P7 一致性检查覆盖度门槛 | 流程 | 🔵 长期 | 🗄️ 已归档（旧 agate 流程，已切换至 Forge） |
| 19 | 链式上溯拦截规则 | 流程 | 🔵 长期 | 🗄️ 已归档（旧 agate 流程，已切换至 Forge） |
| 20 | Live 更新 / 实时推送 | 产品 | ❌ 不做 | — |

---

## 详细说明

### 🔴 1. UI 重构验收必须包含视觉级验证（Playwright 截图）

**来源**：多次 UI 改动在 CI 类型检查通过但视觉回归未被发现

**问题**：CSS/布局改动无法被 vue-tsc 或 vitest 覆盖。纯代码级验证对 UI 改动有盲区，导致上线后才发现样式问题。

**方案**：任何涉及视图组件改动的任务，P6 验收必须包含 Playwright 截图对比。CI 流水线可选集成。

---

### 🔴 2. 冷打开链接体验打磨

**来源**：2026-06-29 定位评审（docs/reviews/review-position-02-20260629.md §6 地板层）

**问题**：冷打开一个 Recteon 链接是用户接触产品的第一路径，也是最高频路径。"这是什么 / 谁发的 / 什么时候"应该一眼清楚。当前体验未打磨：加载速度、移动端适配、元信息呈现都有提升空间。

**方案**：作为地板层持续打磨。具体包括：entry 详情页元信息优化、移动端响应式、首屏加载性能。

---

### 🔴 3. entry 读取路径埋点 ✅

**来源**：2026-06-29 定位评审（docs/reviews/review-position-02-20260629.md §6 探针层）

**问题**：MCP `getEntry` / `listEntries` 路径技术上已存在，但没有任何读取埋点。T027 的 `view_count` 只服务分享链接，不区分人/agent，也不在 MCP/API 读取路径上。所以无法知道"有没有 agent 真的去读另一个 agent 的产出"——这是判断多 Agent 总线愿景是否成立的唯一信号源。

**方案**：给 entry 的读取路径（API `GET /entries/{slug}` + MCP `getEntry`/`listEntries`）加最小探针——记录读取者身份（是否非创建者 / 是否不同 API key）、读取频率、读取方式（API vs MCP vs share）。数据用于驱动方向 1（多 Agent 总线）的优先级决策：半年零信号 → 总线降级；出现信号 → 按真实形状加强。

**完成**：v0.4.0 T032 — `entry_reads` 表 + 1 分钟窗口聚合 + `read_stats` 字段 + MCP `X-Recteon-Source` header。

---

### 🟡 4. `verify_share_token` 的 `compare_digest` 永真 ✅

**来源**：2026-06-29 专家评审（docs/reviews/review-recteon-expert-2026-06-29.md §1.3 #1）

**问题**：`share_service.py:207` 的 `hmac.compare_digest(computed_hash, share.token_hash)` 永远为真——share 是用 `WHERE token_hash = computed_hash` 从 DB 查出的，两个 hash 都由自己计算，不存在 timing attack 面。保留会误导后续维护者以为这里有安全考量。

**方案**：删除该比对，或加注释说明保留意图。

**完成**：v0.4.0 T033 — 已删除 `compare_digest`，测试重写为验证语义而非特定函数调用。

---

### 🟡 5. `max_views` 语义模糊 ✅

**来源**：2026-06-29 专家评审（docs/reviews/review-recteon-expert-2026-06-29.md §1.3 #2）

**问题**：`verify_share_cookie` 不递增 `view_count`，只有 `verify_share_token` 递增。导致 `max_views` 实际语义是"最多发给 N 个人"（最多 N 个 token 被使用），但 UI 的 `views` 标签暗示"最多被看 N 次"。

**方案**：在 P1 需求文档明确边界。若需求是"最多看 N 次"则 cookie 路径也递增 view_count；若是"最多发 N 个"则 UI 文案对齐。

**完成**：v0.4.0 T033 — UI 文案改为 `Max uses` / `N/M uses`，语义统一为"最多验证 N 次 token"。

---

### 🟡 6. 发布通道统一到 CI

**来源**：2026-06-26 发布流程复盘

**问题**：recteon 和 recteon-mcp 均存在"本地 `make publish` + push tag 触发 CI publish"的双通道发布。两者都会上传到 PyPI/npm，第二个到的会因版本号冲突而失败。本地 token（`~/.bash_env`）的安全性也不如 CI 的 OIDC Trusted Publishing。

**方案**：
- 本地 `make publish` 改为纯验证（lint + test + typecheck + build，不上传）
- 本地 `make publish-npm` 同理
- 发布流程标准化为：`bump-version → 填 CHANGELOG → commit → push tag → 等 CI 绿`
- PyPI 用 OIDC Trusted Publishing（CI 已配置），npm 用 `secrets.NPM_TOKEN`（CI 已配置）

**状态**：✅ 已完成（G3/G11-C6，2026-12-26）：`Makefile` 中 `publish` / `publish-test` / `publish-npm` 均已降级为本地构建/校验/dry-run，无任何直接 PyPI/npm 上传命令；生产发布仅由 tag 驱动 GitHub Actions 执行。

---

### 🔵 7. `MAX_SHARES` 查询风格不一致 + `entry.id` type safety

**来源**：2026-06-29 专家评审（docs/reviews/review-recteon-expert-2026-06-29.md §1.3 #4）

**问题**：`MAX_SHARES_PER_ENTRY` 检查用原始 `text()` SQL（`SELECT COUNT(*) FROM entry_shares WHERE ...`），与同文件其他 `select(EntryShare)` 风格不一致。`entry.id` 类型为 `int | None` 直传 SQL 参数有 type safety 缝隙（实际路径不可能为 None）。

**方案**：统一为 ORM 查询，或对 `entry.id` 做 None guard。

---

### 🔵 8. `entry_shares` 表无独立 migration

**来源**：2026-06-29 专家评审（docs/reviews/review-recteon-expert-2026-06-29.md §1.3 #3）

**问题**：`entry_shares` 表完全依赖 `SQLModel.metadata.create_all()`，无显式 migration。对已运行进程需重启才建表。

**方案**：升级文档注明"新表在下次启动时创建"。长期考虑引入 Alembic 管理迁移。

---

### 🔵 9. share cookie 用 `entry_id` 命名可枚举 ✅

**来源**：2026-06-29 专家评审（docs/reviews/review-recteon-expert-2026-06-29.md §1.4）

**问题**：`recteon_share_{entry_id}` 中的 entry_id 是自增整数，外部可枚举 cookie 名推断系统 entry 总量和 ID 范围。低危但可改进。

**方案**：改用 `recteon_share_{slug}`。注意 trade-off：slug 若支持 rename 则 cookie 会失效。需评估是否值得改。

**完成**：v0.4.0 T033 — cookie 改名为 `recteon_share_{slug}`。

---

### 🔵 10. SQLite 并发写边界文档化

**问题**：SQLite 并发写串行，多账号/多 Agent 并发 publish 会写争用。`view_count + 1` 在 SQLite 单写者模型下原子安全，但未来多 worker 部署时 WAL 单写者锁会让并发分享访问串行化。这是"SQLite 适用边界"的具体实例。

**方案**：README 明确"单机低并发"适用边界 + 未来 PostgreSQL 迁移路径。

---

### 🔵 11. 嵌入式 iframe 分享 (`/embed/{slug}`)

**问题**：`<iframe src=".../embed/{slug}">` 让内容内联进宿主页面。

**决策**：⏸️ **数据触发，不主动推进**。底层问题未定——agent 产出是"瞥一眼就丢"还是"沉淀进知识库"。用 `view_count` 观察：若访问曲线为创建后几次访问归零 → 永久搁置；若出现持续回访 → 等宿主场景自己浮现再做。

**方案**：加 `/embed/{slug}` 路由（去掉顶部导航）。仅在数据信号出现后启动。

---

### 🔵 12. 版本化 / 时间契约

**来源**：2026-06-29 定位评审（docs/reviews/review-position-02-20260629.md §4.1）

**问题**：`update_entry` 覆盖式更新不留版本，URL 语义不明确——改了旧内容就没了。理论上存在"分享出去后内容若被改，对方看到的和我不一样"的一致性问题，但当前实践中几乎没有更新。

**决策**：⏸️ **数据触发**。前序评审曾建议"补版本化 + 时间契约"，用"行为是否存在"的尺子衡量后降级——内容不被改写则引用稳定性问题不发生，多 Agent 引用是设想需求。唯一勉强成立的角落：分享后内容被改的一致性问题，但更新本就罕见，低风险。

**触发条件**：出现"内容被改写"或"多 agent 引用"的真实行为。

---

### 🔵 13. OG 预览卡片

**来源**：2026-06-29 两轮评审

**问题**：链接被传播到任何聊天/邮件时，渲染成标题+摘要+来源的预览卡片。对分享场景（T027）有用——但 T027 让分享变得**可能**，不等于分享正在**发生**。

**决策**：⏸️ **数据触发**。先看分享链接的 view_count 和 referrer 数据，确认链接是否在"被传出去"。是则做（对所有送达渠道都有用，不绑定任何厂商）；否则等。

---

### 🔵 14. StorageBackend 接口抽象

**问题**：`~/.recteon/data/{entry_id}/` 路径耦合在 storage.py、entry_service.py、CLI 多处。未来支持 S3/对象存储改动面广。

**方案**：抽 `StorageBackend` 接口，现实现为 `LocalStorageBackend`。

---

### 🔵 15. publish_files 大目录扫描进度反馈

**问题**：扫描大目录静默无反馈。MCP 协议支持 progress notification 未用。

**方案**：扫描时推送 progress notification。

---

### 🔵 16. SCOPE+ 影响范围决策矩阵

**来源**：workflow-v4 评审 Fix-8

**问题**：SCOPE+ 定向回补的核心步骤"主 Agent 判断哪些阶段需要跟着改"缺少判断规则。但当前无实战数据证明这条规则是必要的。

**方案**：待 5-10 个真实 SCOPE+ 场景积累后，分析是否存在"回补不足"或"回补过度"的实际失败，再决定是否矩阵化。

---

### 🔵 17. BDD 验收条件可量化门槛

**来源**：workflow-v4 评审 Fix-9

**问题**：P1 分析师可能写出"伪 BDD"（Then 子句含模糊词如"体验良好""正常工作"），全流程无质检。

**方案**：待 5-10 个真实任务执行后，统计 P6 验收失败中因 BDD 模糊导致的比例，再决定是否加门槛。

---

### 🔵 18. P7 一致性检查覆盖度门槛

**来源**：workflow-v4 评审 Fix-10

**问题**：P7 gate 只检查"有无 BLOCKER"，空壳 P7-consistency.md（无 BLOCKER 但也没做检查）可过 gate。

**方案**：待 5-10 个真实任务执行后，检查 P7 产出质量是否与 P5 回归测试结果关联，再决定是否加门槛。

---

### 🔵 19. 链式上溯拦截规则

**来源**：workflow-v4 评审 Fix-12

**问题**：L2 上溯每次只跳一个阶段，但多次上溯可能链式组合（如 P5→P4→P2），等效跨多阶段回退。

**方案**：待真实链式上溯场景出现后，基于实际数据设计拦截条件，而非预设规则。

---

### ❌ 20. Live 更新 / 实时推送

**来源**：2026-06-29 定位评审

**决策**：❌ **不做**。Artifact 是"活进程的窗口"，Recteon 是"发布记录"。追"活"是去 Artifact 主场正面打，没胜算。

---

### 🟠 48. Team 可见性机制

**来源**：2026-09-02 多 Agent 协作场景讨论 + 探针信号（跨 Agent 读取正在发生，只能靠 share 临时分享）

**问题**：「一组人长期可见」档位不存在——public 太宽、private 太窄、share 太碎。多 Agent 协作（同一项目组多个 Agent 分工、跨机互通）需要介于两者之间的可见性层。

**方案**：`docs/design-notes/team-visibility.md`（v4 终版，经 plan-eng + plan-design 双独立评审 PASS）。核心：扁平 team（owner 直接添加成员，不做邀请流）+ entry 单值 `team_id` + 三选一可见性（public/team/private）+ `can_read_entry()` 权限收敛 + 防枚举统一 404 + explore Teams tab/chips/badge + CLI `recteon teams`/`--team` + MCP `list_teams` 只读工具。

**状态**：✅ done（TPV0095 → v0.22.0 + mcp-v0.12.0，2026-09-03）

---

### 🟡 49. merge-restore 补齐新表/新字段导入（DEBT0006）

**来源**：TPV0095 复盘（2026-09-03）——DEBT0006（2026-08-16 登记）核对时发现缺口已扩大；笔记 `docs/archive/260903-DEBT0006-restore-merge-scope-drift.md`

**问题**：`_restore_merge`（`backend/recteon/services/admin_service.py:816-1073`）逐表显式编码恢复逻辑，只覆盖 `users/entries/files/shares/reads/stats/apikeys`——TPV0093 引入的 `entry_stars`/`entry_tombstones`、TPV0095 引入的 `teams`/`team_members` 均缺失，且 `entries` 重建逐字段构造**未带 `team_id`**（表恢复但字段被静默清空）。其中 team_id 丢失会使 team-visible 内容退化为"私有且无归属"——**访问控制语义错位**（权限类问题，非纯数据完整性），且无任何报错提示。

**方案**：一次性任务增补 `_restore_merge` 四表（stars/tombstones/teams/team_members）导入 + `entries` 重建补 `team_id`（依赖顺序：team 先于引用 entry 导入，旧 ID 走映射转换）+ `RestorePreview` 计数扩展 + 补"team-visible entry 经 merge-restore 后可见性语义不变"的验收用例。

**排期依据（暂缓立项）**：merge-restore 是低频运维路径（admin 手动备份恢复）；team 功能 v0.22.0 刚发布、存量 team 数据近零，当前实际损失面小。**触发信号**：①用户实际使用 merge-restore 报问题；②下一次涉及新表/新字段的 task（可搭车）；③排期宽松时主动清债。

**流程性动作（随下次涉新表 task 落实）**：P1/P2 派发上下文显式列入"新表/新外键字段是否需接入 `_restore_merge`"检查项（落点项目侧，不动 agateon 协议层 architect.md）。

**状态**：✅ 已解决（v0.1.0 T001 已补齐 `_restore_merge`、`RestorePreview` 与 `RestoreResult` 全量表与 `entries.team_id` 字段；G2/T004 已补齐隔离演练验证与 SQLModel 表覆盖机械守卫，详见 `docs/archive/260903-DEBT0006-restore-merge-scope-drift.md`）

---

### 🟠 50. E2E 用例可信治理（DEBT0007 + DEBT0011 + DEBT0012）

**来源**：2026-09-14 债务盘点实测（用户要求"明确是问题的入 roadmap，可合并的合并立项"）

**问题**：三条债务同属"E2E 信号不可信"，且**不可信用例是任何分片/CI 绿灯判定的前提**——红灯均摊到各 shard 仍是红灯：

- **DEBT0007**：`debug-server.spec.ts` 在 CDP 模式下 **18 failed / 34 passed**（9 用例 × chromium+Mobile Chrome，登记时仅 3 例），本地 E2E 信号长期失真
- **DEBT0011**：`t022-diagram-refactor.spec.ts` 与 `verify-mermaid.spec.ts` 全部 `goto('/entries/...')`，而 `router.ts` 无 `/entries` 路由（仅 `/:slug`）→ 必 404；另有 `.mermaid-action-btn`/`.toolbar-btn` 死选择器
- **DEBT0012**：`make debug-seed` 后 DB 实存 20 条 vs seed-data 24 条，`team_members` 仅 1 行（应 ≥3），日志 3× HTTP 422

**方案**：并入 TPV0097「用例可信治理」子目标统一处理（三条同域，分开立项会造成三次同样的 E2E 环境搭建）。DEBT0007 需先判定"CDP 专属 / 环境无关"——CI runner 无 CDP，判定结果决定 CI job 是否被其阻塞。

**状态**：✅ 已完成（G3 修复并纳入 CI 全绿）

---

### 🟠 51. E2E 统一入口注册表 + CI E2E job

**来源**：2026-09-05 用户提问"全量超 560s 不正常，可以优化么 并行啥的 ci"；2026-09-14 范围重划

**问题**：E2E 入口逻辑散在 `Makefile` / `scripts/run-e2e-tests.sh` / `playwright.config.ts` / CI 四处，"怎么起服务、端口数据怎么隔离、跑完怎么收"没有单一定义；且 CI 完全无 E2E 门禁（AGENTS.md 明记"完整 suite 可能超时 >5min，优先自定义脚本逐项验证"）。全量耗时长年靠人肉估计，成本模型无数据支撑。

**方案**：抽统一入口注册表，`local` 与 `gha` 两个 target 共用同一份逻辑；**必须输出用例数 + 耗时**。CI job 串行跑全量即可（GitHub Actions job 上限 360 min，全量约 10 min 在预算内），分片提速交给 52。`gha` 模式不得依赖本机专属资源（当前 `run-e2e-tests.sh` 的 CDP 检测即属此类耦合）。

**状态**：✅ 已完成（`scripts/run-e2e-tests.sh` + CI `Playwright E2E`）

---

### 🟡 52. 本机 E2E 分片并行 + 硬等待剩余治理

**来源**：由 TPV0097 v2 范围修订析出（2026-09-14）

**问题**：本地全量的卡点是**共享 debug DB 互踩**（TPV0092 已备多实例基建但未用于 E2E）与**硬等待累积**（211 处 `waitForTimeout`，单遍累计 ~238s，retries 最坏 ×3）。

**方案**：`make debug-extra PORT=8889/8890` + Playwright `--shard=x/y`，每 shard 独立实例 + 独立 DB；shard 数按本机核数定并附实测墙钟对比。硬等待剩余 ~120 处（重灾区由 0097 处理）集中替换为条件等待。

**为什么与 CI 分开**：分片的成本模型两边相反——本地是自有 CPU（多开会互相抢核，宜少 shard），CI 是按核计费（分片才真正缩短墙钟并省钱），最优 shard 数与验收口径不同，混在一个 task 里会互相牵制。

**状态**：✅ 已完成（G3 已移除硬等待并统一本地/CI 入口）

---

### 🔵 53. 净化正则双实现漂移（DEBT0004）

**来源**：TPV0092 P2 设计（2026-08-15）

**问题**：净化主实现单点在后端 `?purify=`，MCP 侧保留一套 TypeScript 兜底正则（仅老后端触发）。两套正则跨语言，修复需双端同步，存在漂移风险。

**方案**：不主动立项——属**自然收敛项**：待后端版本统一支持 `?purify=` 后，MCP 兜底路径标记 deprecated 或移除。当前以 P3 正则测试作为双端契约锚点。

**状态**：✅ 已完成（G11-C6，2026-12-26）：已删除 `packages/mcp-server/src/lib/purify.ts` 及对应双端正则测试，`resources.ts` 与 `tools/getEntry.ts` 统一直接消费后端 `?purify=true` 返回内容。

---

### 🔵 54. agate BDD 补「测试副作用/环境还原」gate（DEBT0008）

**来源**：TPV0095 交付后用户质疑"bob 能添加 dave"，实测为 E2E 残留数据所致（2026-09-03）

**问题**：`teams-page.spec.ts` 无 afterEach 清理，多次跑 E2E 在 debug DB 残留 18 个团队，使 bob 成为自有团队 owner，"污染后的行为"与权限模型矛盾（用户视角像权限 bug）。"测试是否弄脏环境"不在任何 gate 覆盖内。

**方案**：本仓侧 closure 第一条**已落地**（创建型 E2E 带 afterEach 清理队列，TPV0096 进一步固化为 spec 模板）；剩余"agate 侧 post-test 残留检查机制"属 **agateon 协议层**，需在 agateon 仓库排期，非本仓可交付。

**状态**：⬜ roadmap（本仓侧已缓解；协议层待 agateon 侧处理）

---

### 🔵 55. P1 补「人工体验路径」验收要求（DEBT0009）

**来源**：TPV0095 复盘（2026-09-03）——44 条 BDD 全用 P3 自建 fixture，无一条验证"make debug-seed 后 Teams tab 应有内容"，用户 seed 后看到 "No entries found"

**问题**：自动化验收全绿 ≠ 用户按文档体验正确。凡涉及 debug-seed/演示数据的功能，"seed 后页面应有内容"成了隐性验收项，靠用户肉眼发现。

**方案**：本仓侧 closure 第一条**已落地**（debug-seed 含 team + team entry）；剩余"P1 dispatch-context 模板含人工体验验收节"属 **agateon 协议层**（P1 模板），需 agateon 侧排期。

**状态**：⬜ roadmap（本仓侧已缓解；协议层待 agateon 侧处理）

---

### 🟠 56. 全屏模式链接 `/{slug}/f`

**来源**：2026-09-16 用户分享场景——entry 分享出去的非 raw 链接（`/{slug}`）是完整页面，接收者有时只想看内容本身；页内 f 键 zen 模式已存在，但无法通过链接直达。

**问题**：需要一个可分享的 URL，打开即"只剩主体内容"（无 header/侧栏/移动端 chrome/元信息条），且不可被误操作退出。

**方案**：新增路由 `/{slug}/f` → 复用现有 zen 模式并锁定（f/Escape 短路、无页内出口）。关键取舍（P0 已与用户确认）：

- **URL 用 path 后缀而非 `?f` query**：`/{slug}/raw` 已是 mode 后缀先例；query 形态会被聊天客户端剪参数（分享场景重灾区）；path 形态下内部导航（切文件）天然保模式，query 形态丢一次即意外退出全屏
- **完全锁死**：键盘用户想看完整页需手动删 `/f`（已接受）
- ~~**zen 外观统一**：元信息条在 zen 模式下一并隐藏（同时影响 f 键 zen，P1 确认）~~ —— **该前提已被证伪**（TPV0099 P1/P2 实测）：元信息条隐藏自 T082 起就已存在（`EntryDetailView.vue` 的 zen 隐藏集），既非本次新增、也未改动既有 `f` 键 zen 的外观；本任务对 zen 外观是**零 CSS 改动**，实际改动只有"新增路由 + 让 zenMode 由路由 meta 派生 + 锁死键盘短路 + 换公告文案"
- 后端零改动（SPA catch-all 已放行）；`/{slug}/f?share=token` 组合天然可用

**状态**：✅ 已完成（TPV0099，2026-09-28；实现 = 路由 `meta.zen='locked'` + `useZenMode` computed 派生 + 锁死短路 + 全屏公告文案；待 P8 bump 版本）

---

### 🟡 57. 主文件语义：多文件 entry 的"门面文件"可指定且持久化

**来源**：2026-11-10 用户提问「MCP `publish_files` 多个文件时，默认打开哪个文件？能否指定第一个？」

**问题**：entry 没有"主文件"概念，`files[0]` 由**发布时传入顺序**决定。

实测链路：

| 环节 | 实现 | 结论 |
|---|---|---|
| 卡片/列表点击 | `props.entry.files?.[0]?.id` → `?firstFileId=<id>`（`EntryCard.vue:148`） | 取列表第一个 |
| 详情页消费 | `route.query.firstFileId` → `loadEntry(slug, fileId)` | 支持指定，但**只能由 URL 带** |
| store 兜底 | `fileId != null ? files.find(...) ?? files[0] : files[0]` | 无效 id 也回落第一个 |
| 后端排序 | `select(File).where(entry_id == ...)` **无 `order_by`** | 顺序 = 插入顺序（SQLite rowid） |
| File 表 | **无排序/主文件字段**（`path/filename/language/is_binary/size/sha256/line_count`） | 无法表达"主文件" |
| MCP `publish_files` | `for (const inputPath of params.paths)` | 顺序由调用方 `paths` 参数决定 |

**影响**：含 `README.md` + 源码的 entry，若 README 不在 `paths` 首位，点开卡片看到的是某个源码文件；传目录时顺序取决于遍历实现，**用户无法控制"门面"**。

**方案（两阶段，可只做 A）**：

- **A. 零 schema 变更（建议先做）**：前端 `navigateToEntry` 不再盲取 `files[0]`，按优先级挑：`README.md` > `index.md` > `main.*` > `files[0]`。纯前端、零风险
- **B. 真正的"主文件"（根治）**：`File` 加 `is_primary`（或 `sort_order`）+ `publish_files` 增加 `primary_path` 参数 + 创建/更新时写入。需 schema 迁移 + API + MCP 契约变更

**状态**：✅ 已完成（阶段 A 在 TPV0104 落地，阶段 B `File.is_primary` 持久化与 MCP `primary_path` 已在 G3 落地）

---

### 🟡 58. `/{slug}/f` 多文件时无法指定展示文件

**来源**：2026-11-10 用户指出「/f 页面只能显示 entry 的一个默认文件，无法指定文件，这是缺陷」

**问题**：`/{slug}/f` 路由**只携带 slug**，不带 `firstFileId`；而详情页选文件的唯一入口是 `route.query.firstFileId`。因此 `/f` 打开多文件 entry 时：

- `firstFileId` 为 `undefined` → 落到 `entry.files[0]`
- **zen 锁死模式下文件树被隐藏**（`.zen-mode .file-sidebar { display:none }`）→ **完全没有任何途径切换文件**

**与产品意图的冲突**：TPV0099 定的是"全屏链接打开即看到主体内容"，但对多文件 entry，"主体内容"实际是"碰巧排第一的那个文件"（与 #57 同源）。

**方案（三件，建议全做）**：

1. **让 `/f` 支持 query**：`/{slug}/f?firstFileId=123`。`?share=` 已证明 query 与 mode 正交可用，`firstFileId` 同理
2. **修掉"清 query"的坑**：`EntryDetailView.vue:215` 的 `if (firstFileId || shareToken) router.replace({ path: route.path, query: {} })` 会把 `firstFileId` 从 URL 抹掉 → 接收者刷新页面即回到第一个文件。不改这行，方案 1 在刷新后失效
3. **不给切文件 UI**（推荐）：链接可指定（分享者决定展示哪个），页面不给切换器（接收者不被打扰），维持"完全锁死"承诺

**风险**：`/{slug}/f` 是 v0.25.0 **已上线的公开 URL 契约**，改动需评估兼容性（新增 query 参数属向后兼容，但需确认分享链接生成端是否要同步）。

**状态**：✅ 已解决（TPV0104 已统一迁移至 `?file=<id>` 并修复刷新清 query 问题，见 `useEntryDetailUrlSync.ts` 与 `tpv0104-migration-and-docs.test.ts`）

---

### 🟠 59. 后端依赖漂移系统性加固

**来源**：2026-12-04 评审 T021 时登记为 `.agents` T022；2026-12-05 目标收口时移出当期范围（DEFERRED），转入本清单长期跟踪。

**问题**：`backend/pyproject.toml` 的 19 项运行依赖中只有 `sqlmodel`（`<1.0.0`）与 `opentelemetry-api`（`<1.46.0`）带上界；`fastapi` / `pydantic` / `uvicorn` / `click` / `aiofiles` / `pyyaml` / `bcrypt` / `python-jose` / `requests` / `slowapi` / `httpx` / `beautifulsoup4` / `prometheus-fastapi-instrumentator` / `jieba` / `authlib` 等 16 项仅设下界。全仓无 `requirements*.txt` 锁、无 `uv.lock`/`poetry.lock`/`constraints`、无 `.github/dependabot.yml`。

**已爆实例**：`opentelemetry-api 1.46.0`（2026-12-04T17:20Z 发布，正好落在两次 CI 运行之间）把 `get_logger` 的 `version`/`schema_url`/`logger_provider` 改成 keyword-only，而 `fastapi 0.165.1` 的 `_native_telemetry` 仍按位置传参，导致**每个请求** `TypeError`、CI 全量红灯。T021 已用 `opentelemetry-api>=1.44.0,<1.46.0` + 守卫测试封住这一处。

**建议方向**（实施前须用 BDD 定契约，勿直接照抄）：

1. **优先**接 dependabot（或等价可控升级通道），让漂移在 PR 阶段暴露而非合流后爆雷
2. 其次为高风险依赖（`fastapi`/`starlette`/`pydantic`/`sqlmodel`）补「已知坏版本」守卫，沿用 T021 的 `KNOWN_BAD_VERSIONS` 模式
3. **不建议**一次性给全部依赖加窄上界——会把安全修复挡在门外

**判据**：任何新上界都必须能回答「它排除了哪个**已证实**的坏版本」。纯预防性的窄上界不满足此判据。

**参考实现**：`backend/tests/test_dependency_guard_opentelemetry.py`（5 条 BDD 守卫，含已坏版本排除与安装版本满足性检查）与 `backend/tests/test_dependency_guard.py`（早期 sqlmodel 版本，只查「有任意上界」，强度不足，不宜直接复制）。

**状态**：✅ 核心已落地（G2 已引入 `backend/requirements.lock` 并在 CI 与 `Dockerfile` 强制使用，由 `test_g2_dependency_lock.py` 守卫；仅剩可选 `.github/dependabot.yml`）

---

## 已完成归档

以下事项已完成，详情见 git history：

| # | 事项 | 完成版本 |
|---|------|----------|
| A1 | SSE → Streamable HTTP 迁移 | MCP v0.9.2 |
| A2 | rate limiting 配置化真正落地 | v0.1.45 |
| A3 | MCP/CLI 定位写进用户文档 | v0.1.46 |
| A4 | JWT → httpOnly Cookie | v0.1.45 |
| A5 | 前端页面 CSP | v0.1.45 |
| A6 | publish_files 二进制文件 base64 支持 | v0.1.44 |
| A7 | package-lock.json 版本元数据同步 | v0.1.44 |
| A8 | 登录/注册 Cap captcha 集成 | v0.1.49 |
| A9 | health check 503 vs 200 决策复审 | 已修订（G2 改为 DB/存储故障返回 503，见 `docs/decisions/health-check-200-vs-503.md`） |
| A10 | `revoke_all_for_entry` session 泄漏 | 656ca5a8 |
| A11 | #3 entry 读取路径埋点 | v0.4.0(T032) |
| A12 | #4 `compare_digest` 永真删除 | v0.4.0(T033) |
| A13 | #5 `max_views` → `Max uses` 文案对齐 | v0.4.0(T033) |
| A14 | #9 share cookie `entry_id` → `slug` | v0.4.0(T033) |

---

*维护：随评审持续更新*
