# 客服 Agent 编排学习实验

这是一个用于学习 LangGraph、Skills、MCP、Tool Calling、Checkpoint 和多 Agent 编排的客服 Demo。它不包装成商业项目，也不追求一个模式解决所有问题；四种编排分别处理四类客服场景，并各自与单 Agent 基线比较成本和效果。

## 五种运行模式

| 模式 | 客服问题 | 编排方式 |
| --- | --- | --- |
| `agent` | 四类场景的通用对照组 | 单 Agent 动态加载 Skills 和工具 |
| `pipeline` | 标准、规则明确的退款请求 | 证据→政策→回复→质检固定 SOP |
| `supervisor` | 安全与账务混合工单 | Supervisor 动态委派领域专家 |
| `handoff` | 技术问题逐步转为账务、挽留问题 | 专家自主发起结构化交接 |
| `debate` | 高金额、账号风险等争议决策 | 客户/政策/风险三方分析，Judge 裁决 |

它们共享无状态 Runtime，但不共享对话、Prompt、Skill 或权限。跨 Agent 只传递结构化证据、结论和 `HandoffPacket`。Skill 可以申请工具，最终能力仍受 `AgentSpec`、工作流白名单和资源作用域共同限制。

## 项目结构

```text
agents/           单 Agent 与四种编排图
runtime/          Agent 循环、Checkpoint、MCP、权限、审计和指标
skills/registry/  各角色的运行时 Skills
mcp_server/       PostgreSQL 仓储、FastMCP 服务、Schema 和种子数据
domain/           共享结构化契约
evals/            四套 JSONL 配对评测及报告工具
tests/            无外部依赖的单元测试
```

## 本地准备

项目要求 Python 3.12+ 和 `uv`：

```bash
uv sync --frozen
cp .env.example .env
```

本地创建两个 PostgreSQL 数据库。连接串中的密码仅为占位符，请在 `.env` 中替换：

```bash
SUPPORT_OPS_POSTGRES_DSN=postgresql://postgres:change-me@127.0.0.1:5432/support_ops
LANGGRAPH_CHECKPOINT_POSTGRES_DSN=postgresql://postgres:change-me@127.0.0.1:5432/support_ops_checkpoint

createdb support_ops
createdb support_ops_checkpoint
psql "postgresql://postgres:change-me@127.0.0.1:5432/support_ops" -f mcp_server/schema.sql
psql "postgresql://postgres:change-me@127.0.0.1:5432/support_ops" -f mcp_server/seed.sql
uv run --frozen python -m runtime.checkpoint --setup
```

`support_ops` 保存客服业务数据；`support_ops_checkpoint` 只保存 LangGraph Checkpoint。程序不会自动创建数据库，也不会读取文档之外的本地密码。

## 运行与审批恢复

先在 `.env` 配置 OpenAI-compatible 模型，然后按匹配场景运行：

```bash
uv run --frozen python app.py T-PIPELINE --mode pipeline
uv run --frozen python app.py T-SUPERVISOR --mode supervisor
uv run --frozen python app.py T-HANDOFF --mode handoff
uv run --frozen python app.py T-DEBATE --mode debate
uv run --frozen python app.py T-PIPELINE --mode agent
uv run --frozen python app.py T-PIPELINE --mode pipeline --request "请核对重复扣费并准备退款草稿"
```

`--request` 是可选参数；省略后仍可按原来的工单 ID 用法运行。单 Agent 将它作为 user message 接收，四种编排把它放入各角色的结构化 context，不会把评测输入拼进 system prompt。

写工具不会被全局开关绕过。图遇到写操作时返回 `waiting_approval`、`run_id` 和待审批参数；使用相同模式、工单和运行 ID 恢复：

```bash
uv run --frozen python app.py T-PIPELINE --mode agent --resume run_xxx --approve
uv run --frozen python app.py T-PIPELINE --mode agent --resume run_xxx --reject
```

Runtime 根据 `run_id + Agent + tool_call_id` 注入稳定 `operation_id`，MCP 仓储在同一 PostgreSQL 事务中记录操作结果，恢复或重试不会重复写业务表。

## 测试与配对评测

离线测试使用 Fake LLM、Fake MCP 和 `InMemorySaver`，不会连接模型或 PostgreSQL：

```bash
uv run --frozen python -m unittest discover -s tests -v
uv run --frozen python -m compileall -q agents domain runtime mcp_server evals tests app.py config.py
```

`evals/pipeline_cases.jsonl`、`supervisor_cases.jsonl`、`handoff_cases.jsonl` 和 `debate_cases.jsonl` 互不混评。`--run-suite` 会把每条 `case.input` 作为 `request` 传入真实入口。以下以 Pipeline 套件为例，依次生成单 Agent raw、对应编排 raw，再用 `--agent-results` 输出 pair delta：

```bash
mkdir -p results
uv run --frozen python -m evals.runner \
  --suite pipeline --mode agent --run-suite \
  --raw-output results/pipeline-agent.jsonl
uv run --frozen python -m evals.runner \
  --suite pipeline --mode pipeline --run-suite \
  --raw-output results/pipeline-orchestration.jsonl
uv run --frozen python -m evals.runner \
  --suite pipeline --mode pipeline \
  --results results/pipeline-orchestration.jsonl \
  --agent-results results/pipeline-agent.jsonl
```

配对报告比较任务成功率、模型调用、可用 Token、工具调用和耗时；不输出跨套件“全局最佳模式”。

## 已知边界

这是本地学习 Demo，不包含生产身份认证、租户隔离、长期记忆、队列或完整可观测平台。当前提交只完成 Fake LLM/Fake MCP/`InMemorySaver` 的离线验证；没有据此声称真实模型或真实 PostgreSQL 已验证。仅当 `SUPPORT_OPS_TEST_POSTGRES_DSN` 和 `LANGGRAPH_TEST_CHECKPOINT_DSN` 都显式提供时，测试才会连接指定测试库，否则 PostgreSQL 集成检查按设计跳过。

人工审批由 LangGraph Runtime 强制，MCP 服务端负责资源归属与幂等；直接调用 MCP 会绕过 Runtime 审批，因此不具备生产安全性。真实部署仍需在服务端补齐身份认证、授权、审批凭证、密钥管理和数据库权限隔离。
