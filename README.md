# Agent Orchestration Lab

同一张重复扣费工单，交给一个能查订单的 Agent，和交给核验、政策、起草、质检四个角色，处理结果有什么差别？

这个客服实验用 LangGraph 实现四种编排，并为每种场景保留单 Agent 对照组。你可以从同一批示例工单出发，检查回复引用的证据、写操作是否需要审批，以及每次处理消耗的模型调用、工具调用、Token 和时间。

## 选择实验场景

| 模式 | 示例工单 | 处理流程 |
| --- | --- | --- |
| [单 Agent](agents/single_agent.py) · `agent` | 下列任意工单 | 先查询工单，再按工单类别加载 Skills，按已核验的客户和订单限制工具访问范围 |
| [固定流程](agents/pipeline.py) · `pipeline` | `T-PIPELINE` 重复扣费 | 核验证据、判断政策、起草回复、质检，默认最多修订两轮 |
| [动态委派](agents/supervisor.py) · `supervisor` | `T-SUPERVISOR` 异常登录后出现扣费 | 由主管角色决定向哪些领域专家委派任务 |
| [角色交接](agents/handoff.py) · `handoff` | `T-HANDOFF` 升级未生效，用户考虑取消续费 | 专家通过结构化交接包转交问题和证据 |
| [多方评议](agents/debate.py) · `debate` | `T-DEBATE` 高风险大额退款 | 分别从客户权益、退款政策和账号风险出发分析，再交给裁决角色判断 |

## 先跑离线测试

在仓库根目录使用 Python 3.12+ 和 `uv`。安装依赖后，默认测试使用模拟模型、模拟 MCP 工具和内存检查点，无需模型密钥或 PostgreSQL。

```bash
uv sync --frozen
uv run --frozen python -m unittest discover -s tests -v
uv run --frozen python -m compileall -q agents domain runtime mcp_server evals tests app.py config.py
```

仅当同时设置 `SUPPORT_OPS_TEST_POSTGRES_DSN` 和 `LANGGRAPH_TEST_CHECKPOINT_DSN` 时，[集成测试](tests/test_checkpoint_integration.py) 才会连接指定的测试库并初始化检查点表。离线测试不验证真实模型和数据库的行为。

## 在本地运行工单

### 1. 配置模型与数据库

将 [.env.example](.env.example) 复制为 `.env`，已有配置时跳过复制。使用支持工具调用的 OpenAI 兼容接口，填写 `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL` 和 `MODEL`。如果不使用 Langfuse，请保持 `LANGFUSE_ENABLED=false`。

准备两个独立的 PostgreSQL 数据库，在 `.env` 中填写实际连接串并替换密码占位符。

| 配置项 | 示例库名 | 用途 |
| --- | --- | --- |
| `SUPPORT_OPS_POSTGRES_DSN` | `support_ops` | 示例工单、订单、审批后写入的业务记录 |
| `LANGGRAPH_CHECKPOINT_POSTGRES_DSN` | `support_ops_checkpoint` | LangGraph 运行状态和审批恢复 |

以下命令假定本机 PostgreSQL 使用默认端口，用户为 `postgres`。已有数据库可跳过 `createdb`。请使用专用实验库，种子脚本会更新同 ID 的示例记录。

```bash
createdb -h 127.0.0.1 -U postgres support_ops
createdb -h 127.0.0.1 -U postgres support_ops_checkpoint
psql -h 127.0.0.1 -U postgres -d support_ops -v ON_ERROR_STOP=1 \
  -f mcp_server/schema.sql -f mcp_server/seed.sql
uv run --frozen python -m runtime.checkpoint --setup
```

### 2. 用同一张工单对照运行

[命令行入口](app.py) 会通过标准输入输出启动本地 FastMCP 服务。以下命令会调用配置的真实模型，请使用示例数据。

```bash
uv run --frozen python app.py T-PIPELINE --mode agent
uv run --frozen python app.py T-PIPELINE --mode pipeline
```

对比两次输出的 `result`、`trace`、`diagnostics` 和 `metrics`。例如，固定流程中的质检结果和修订次数会出现在 `diagnostics` 中。也可以换场景，或用 `--request` 补充用户请求。

```bash
uv run --frozen python app.py T-SUPERVISOR --mode supervisor
uv run --frozen python app.py T-HANDOFF --mode handoff
uv run --frozen python app.py T-DEBATE --mode debate
uv run --frozen python app.py T-PIPELINE --mode agent --request "请核对重复扣费并准备退款草稿"
```

单 Agent 会把 `--request` 作为用户消息接收。四种编排会把它放进角色的结构化上下文，避免把用户输入拼进系统提示。

### 3. 处理待审批操作

`pipeline` 的四个角色只能核验和提出建议。切换到 `agent` 后，如果模型请求创建退款草稿、写内部备注或升级工单，运行时会暂停并返回 `waiting_approval`、`run_id` 和 `pending_action`。

检查参数后，保持工单和模式不变，把 `run_xxx` 换成对应的 `run_id`。以下两条命令只选一条。

```bash
uv run --frozen python app.py T-PIPELINE --mode agent --resume run_xxx --approve
uv run --frozen python app.py T-PIPELINE --mode agent --resume run_xxx --reject
```

[运行时](runtime/agent_runtime.py) 根据运行 ID、角色名和工具调用 ID 生成 `operation_id`。[仓储层](mcp_server/repository.py) 在同一事务中写入业务记录和操作结果，重复提交相同操作时可复用已有结果。创建退款草稿不会实际转账。

## 配对评测

[四套评测数据](evals/) 各含 3 条样例。每次比较使用同一套样例和同一个模型，分别运行 `agent` 与该场景对应的编排。以 `pipeline` 为例，前两条命令调用真实模型，以每条样例的 `input` 作为用户请求。最后一条读取保存的结果，按 `case_id` 配对生成报告。

```bash
uv run --frozen python -m evals.runner \
  --suite pipeline --mode agent --run-suite \
  --raw-output logs/evals/pipeline-agent.jsonl
uv run --frozen python -m evals.runner \
  --suite pipeline --mode pipeline --run-suite \
  --raw-output logs/evals/pipeline-orchestration.jsonl
uv run --frozen python -m evals.runner \
  --suite pipeline --mode pipeline \
  --results logs/evals/pipeline-orchestration.jsonl \
  --agent-results logs/evals/pipeline-agent.jsonl
```

[评测器](evals/evaluators.py) 按推荐动作、证据、审批标记和禁止表述等规则判分。[报告](evals/runner.py) 中的 `delta` 等于编排组减去单 Agent 组。某项指标缺少样本时，该项均值和差值显示为 `null`，可查看 `metric_samples`。样例只覆盖对应场景，适合逐条检查差异。

## 设计边界

- [角色定义](runtime/agent_spec.py)、[Skills](skills/registry/)、工作流和资源范围共同限制可用工具。各角色保留独立会话，通过结构化上下文传递证据和结论。
- 人工审批由 LangGraph 运行时执行，直接调用 MCP 会绕过这一步。这个本地实验没有生产级的身份认证、租户隔离或服务端审批凭证校验。
- 示例侧重编排、工具调用和检查点恢复，未实现长期记忆、任务队列或完整可观测平台。不要将真实工单、密钥、审计日志或评测原始输出提交到仓库。
