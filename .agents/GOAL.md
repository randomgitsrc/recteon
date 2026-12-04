# Recteon 分布式多 Agent 协作总纲（v4.2 · 稳定北极星契约）

> 职责边界：本文件只承载**稳定的北极星目标、产品边界、里程碑验收标准与治理制度**（仅在战略/计划修订时更新）；会随开发轮次持续演进的技术栈命令、环境踩坑、架构细节与经验教训，统一维护在 **`.agents/PLAYBOOK.md`**（持久仓级规范同步至根目录 `AGENTS.md`）。

## 1. 北极星目标与边界
将 **Recteon** 升级为**“面向人类与 AI Agent 的双面交付层（Human-Readable, Agent-Recallable Artifact Layer）”**，保持 **MIT 开源自托管版** 与 **官方公共云（`recteon.com` + `hub.recteon.com`）** 100% 路径同构。

- **核心口号**：`Rendered for humans. Structured for agents.`（人眼所见即成品，机读所取即结构）
- **双站点拓扑**：
  - `recteon.com`：Cloudflare Pages 静态门户与文档站（零 Cookie、零后端状态、零用户 UGC）
  - `hub.recteon.com`：官方公共单体主实例（`recteon serve`，同源承载控制台、`/mcp`、`/oauth/*`、展示页与 `/raw`）
- **Anti-Goals（明确不做）**：免登录匿名公网托管、全栈动态 Web/数据库托管、多人实时协同编辑器。

---

## 2. 工程质量与 BDD/TDD 闭环
1. **单轮单切片（One-Task-Per-Run）**：每轮只推进 **1 个任务实施** 或 **1 个 `IN_REVIEW` 独立评审**。
2. **BDD 契约 + TDD 红绿重构**：
   - 每个任务开工前先明确 Given/When/Then 行为契约（BDD），按 **Red（先写失败测试）→ Green（最小实现通过）→ Refactor（整理与 Lint）** 推进。
   - 严禁通过弱化断言或过度 Mock 绕过真实行为。
3. **三层验证金字塔（Default-FAIL 证据契约）**：
   - **L1 微任务验证（每轮必跑）**：对应单测/契约测试 + 类型/Lint（`verify_cmd` 退出码 `0`），记录至 `.agents/PROGRESS.jsonl`。
   - **L2 里程碑集成验证（每阶段收口）**：跨模块集成测试 + 云端全量 CI 绿灯。
   - **L3 最终总体实际验证（合入 `main` 前强制）**：禁止仅凭单测绿灯宣称完工；必须在真实隔离环境完成打包安装、启动真实 `recteon serve` 与 `recteon-mcp serve`、实测核心 API/安全响应头/脱敏 OG/`/{slug}.md`/MCP 链路，验收证据落盘后才可合流 `main`。
4. **可迭代计划 + 独立双评审**：
   - 发现计划缺陷或 CI 瓶颈时，允许经独立专家视角评审后修订 `GOAL.md` / `TASKS.yaml`（记录 `plan_update`）。
   - 状态流转 `TODO -> IN_PROGRESS -> IN_REVIEW -> DONE`（异常 `BLOCKED`）；实施者只能置 `IN_REVIEW`，由**下一轮全新无状态会话**独立审查 diff、重跑验证、核对安全/CI/文档后才可置 `DONE`。
5. **全局 CI 效率 + 活体规范与文档治理**：
   - 涉及 CI 的轮次必须审视全局耗时并记录趋势。
   - 每轮沉淀的新踩坑/新命令/新红线及时写入 `.agents/PLAYBOOK.md`（持久仓级规则同步根目录 `AGENTS.md`）；关联文档及时更新，过时文档归档至 `docs/archive/`。

---

## 3. 多槽位错峰接力、无条件防冲突锁与零弹窗红线
- **禁止递归自建定时器**：受平台防递归安全策略约束，严禁在任何定时触发回合内尝试创建一次性快启或子定时任务。
- **多槽位错峰接力机制（方案二）**：流水线由多账号、多错峰定时槽位（如 `Account_A_00`、`Account_A_15`、`Account_B_30`、`Account_B_45`、`Account_A_00` 等，每 15 分钟一个心跳刻度）驱动。任何节点在完成当前切片、更新 `.agents/HANDOFF.md` 并将 `.agents/lock.json` 置为 `unlocked` 后，**只需推送 `dev/auto-dev` 分支并优雅退出**，下一棒将由紧随其后的 15 分钟定时槽位自动唤醒接管。
- **无条件防自冲突锁校验**：采用单调递增整型 `fencing_token` + 45 分钟短租约 + Git CAS 原子提交 + 终推前防僵尸覆盖校验。只要 `.agents/lock.json` 的 `status == "locked"` 且当前 UTC 时间早于 `expire_at`，**无论 `owner` 是谁（哪怕是同一账号的不同时间槽位），均无条件静默跳过并退出**。
- **合流门禁**：仅当 `TASKS.yaml` 全部 `DONE` 且 L3 总体实际验证通过后，才切出 `feat/` 分支推送触发云端 `auto-pr.yml` 自动合入 `main`。
