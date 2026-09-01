# Support Ops Copilot 学习实验室

这是一个围绕客服工单场景搭建的 AI 应用学习 Demo，用同一套状态和领域模型对比固定工作流、Supervisor、角色交接、结构化辩论，以及真正连接 Skills、Tool Calling 和 MCP 的单 Agent 循环。

## 学习内容

| 模式       | 入口                | 主要学习点                                                          |
|------------|---------------------|---------------------------------------------------------------------|
| Pipeline   | `--mode pipeline`   | 固定 SOP、条件边、质检与有限修订                                    |
| Supervisor | `--mode supervisor` | 状态驱动路由、确定性闸门、循环调度                                  |
| Handoff    | `--mode handoff`    | `Command(goto=...)`、交接白名单、角色级 Skill 与工具边界            |
| Debate     | `--mode debate`     | 多角色状态汇总和裁决拓扑                                            |
| Agent      | `--mode agent`      | LLM 决策、Tool Calling、MCP Observation、动态 Skill、审批与停止条件 |

前四种模式可离线运行，用于观察 LangGraph 编排。`agent` 模式才会调用模型和 MCP 工具。

## Agent 执行链路

```mermaid
flowchart LR
    U["工单 ID"] --> A["单 Agent"]
    S["Skills 注册表"] --> A
    A -->|" tool_calls "| P["工具策略与审批"]
    P --> C["MCP Client"]
    C --> M["FastMCP Server"]
    M --> D["MySQL"]
    D -->|" Observation "| A
    A -->|" 继续或结束 "| R["最终答复与审计轨迹"]
```

Agent 初始只加载通用 SLA 和回复风格 Skill。查询工单后，会根据 `category` 和风险动态加载退款或安全 Skill，并据此缩小可见工具集合。写工具默认被阻止，只有显式开启审批开关才会执行。

## 项目结构

```text
agents/          LangGraph 工作流、Handoff 和单 Agent 工具循环
runtime/         LLM、Skills、MCP Client、工具策略与审计
mcp_server/      FastMCP 服务、MySQL 仓储、建表与示例数据
domain/          共享结构化模型
skills/registry/ 本地 SKILL.md 注册表
evals/           确定性评测器和数据集
tests/           无外部服务依赖的单元测试
app.py           统一命令行入口
```

## 安装与配置

项目要求 Python 3.12 及以上，并使用 `uv` 管理依赖：

```bash
uv sync --frozen
cp .env.example .env
```

如需运行 `agent` 模式，在 `.env` 中填写 OpenAI 兼容模型配置，并准备 MySQL：

```bash
mysql -u root -p -e "CREATE DATABASE IF NOT EXISTS support_ops CHARACTER SET utf8mb4"
mysql -u root -p support_ops < mcp_server/schema.sql
mysql -u root -p support_ops < mcp_server/seed.sql
```

`.env.example` 已列出 `DEEPSEEK_API_KEY`、模型地址、MySQL 连接和可选 Langfuse 配置。不要提交真实密钥或客户数据。

## 运行示例

运行不依赖外部服务的基线模式：

```bash
uv run --frozen python app.py T-1001 --mode pipeline
uv run --frozen python app.py T-1001 --mode supervisor
uv run --frozen python app.py T-1001 --mode handoff
uv run --frozen python app.py T-1001 --mode debate
```

运行真实单 Agent 工具循环：

```bash
uv run --frozen python app.py T-1001 --mode agent --max-steps 6
```

当退款或安全 Skill 开放 `draft_refund_request`、`mark_ticket_escalated` 等写工具后，它们仍会默认返回“需要人工审批”。`append_internal_note` 当前没有被任何 Skill 授权，因此不会暴露给模型。仅在理解会产生数据库写入后使用：

```bash
uv run --frozen python app.py T-1001 --mode agent --approve-write-tools
```

也可以单独启动 MCP 服务：

```bash
uv run --frozen python -m mcp_server.server --transport stdio
uv run --frozen python -m mcp_server.server --transport http --port 8770
```

审批策略目前实现在 Agent 客户端侧。直接连接 MCP stdio/HTTP 服务会绕过这一层，因此它只适合本地学习；真实系统还需要在 MCP 服务端或业务层再次做身份认证、授权和审批校验。

## 测试

测试通过 Fake LLM 和 Fake MCP 验证 Agent 循环，不需要 API Key、网络或 MySQL：

```bash
uv run --frozen python -m unittest discover -s tests -v
uv run --frozen python -m compileall -q agents domain runtime mcp_server evals tests app.py config.py
```

重点覆盖 Skill 选择与工具白名单、动态加载、写操作审批、最大步数退出，以及 Handoff 能力边界。

## 扩展一个 Skill

在 `skills/registry/<skill-name>/SKILL.md` 中添加 frontmatter 和正文：

```yaml
---
name: example-skill
description: 说明什么时候加载该 Skill
allowed-tools: [ get_ticket, search_similar_tickets ]
---
```

然后在 `runtime/skills.py` 的选择逻辑中加入触发条件。Skill 正文会进入 system prompt，`allowed-tools` 决定模型本轮能看到哪些 MCP 工具。

## 当前边界

本项目刻意不实现长期记忆、并行 Agent、消息队列、Web UI 和部署。Supervisor、Handoff 与 Debate 保留为可观察的编排模式；`agent` 模式专注展示一个最小但完整的“决策 → 工具 → Observation → 再决策”循环。
