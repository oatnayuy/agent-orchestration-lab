# 客服 Agent 编排实验室设计

## 目标

将当前客服 Copilot 从“四个确定性编排骨架 + 一个单 Agent”改造成五种真实、可运行、可评测的 Agent 策略：单 Agent 基线、Pipeline、Supervisor、Handoff 和 Debate。四种编排分别解决不同形态的客服问题，单 Agent 在每组场景中作为成本与效果基线。

本轮采用“最小但完整的 Agent 学习闭环”：保留 Skills、MCP 和 Tool Calling，补齐结构化输出、LangGraph Checkpoint、人工审批、写操作幂等和分场景评测。长期记忆、Web UI、部署、多租户和生产级身份认证不在本轮范围内。

## 场景与模式

| 模式 | 场景 | 核心协作方式 |
|---|---|---|
| `agent` | 四类场景的通用基线 | 一个通用 Agent 独立查询、判断、行动和结束 |
| `pipeline` | 标准化重复扣费与退款 SOP | 证据核验、政策判断、回复、质检 Agent 固定顺序执行 |
| `supervisor` | 未知登录、异常扣费、资料修改等跨领域工单 | Supervisor 根据状态动态委派安全、账务等专家 Agent |
| `handoff` | 技术故障逐步转为退款、退订和留存问题 | 当前专家自主发起受白名单约束的职责交接 |
| `debate` | 超期大额退款、证据不足、疑似滥用等高风险例外 | 客户权益、政策、风险 Agent 独立分析，Judge 裁决 |

四种编排不互相争夺“全局最优”。评测采用四组配对实验：`agent` 分别与对应编排运行相同场景，计算效果提升和成本增量。

## 共享 Agent Runtime 与隔离边界

五种模式复用同一套无状态执行引擎，但不共享 Agent 的 Prompt、Skills、工具权限和消息历史。每次执行创建独立 `AgentSession`，并由 `AgentSpec` 声明角色目标、最大工具权限、Skill、输出 Schema 和步骤预算。

共享数据仅限经过校验的 `CaseState`，包括工单、客户、订单、订阅、证据、已完成任务和待处理动作。Agent 之间只传递结构化 `AgentResult` 或 `HandoffPacket`，不得传递隐藏推理、完整消息历史或发送方权限。

有效工具集合按以下边界计算：

```text
角色工具上限 ∩ 工作流工具上限 ∩ 当前资源作用域 ∩ 当前 Skill 请求
```

显式禁止和审批规则优先。Skill 只能请求能力，不能给角色授权；超出 `AgentSpec` 上限时配置加载失败。规则优先级为：安全与审批规则 > 工作流规则 > 角色约束 > 领域 Skill > 回复风格 Skill。

单 Agent Runtime 本身改造成 LangGraph Subgraph：

```text
decide → tool/interrupt → observe → decide → validate/finish
```

Pipeline、Supervisor、Handoff 和 Debate 只定义拓扑、角色和状态转换。

## 状态与输出契约

运行状态至少包含：

- `run_id`、`mode`、`ticket_id`、`status` 和当前节点；
- 共享 `CaseState` 与按 Agent 隔离的 Session 状态；
- 已验证证据、待审批动作、停止原因；
- LLM 调用、Token、工具调用、耗时和重试指标。

状态限定为 `RUNNING`、`WAITING_APPROVAL`、`NEEDS_INPUT`、`COMPLETED` 或 `FAILED`。五种模式最终统一返回结构化 `SupportCaseResult`，包含客户回复、内部备注、分类、风险、建议动作、审批状态和实际查询过的证据。模式可保留自己的中间结构，例如 Debate 的观点和裁决，但不能替代公共最终契约。

最终校验器必须确认：证据确实被成功查询、必要动作存在、禁止动作未发生、写操作状态与审批状态一致。信息不足时返回 `NEEDS_INPUT`，不能用模型猜测补齐。

## PostgreSQL 与 Checkpoint

业务数据和 LangGraph Checkpoint 统一使用本地 PostgreSQL 实例，但分成两个数据库：

```text
support_ops             # MCP 客服业务数据
support_ops_checkpoint  # LangGraph 内部 Checkpoint
```

`.env.example` 只提供占位 DSN：

```dotenv
SUPPORT_OPS_POSTGRES_DSN=postgresql://postgres:change-me@127.0.0.1:5432/support_ops
LANGGRAPH_CHECKPOINT_POSTGRES_DSN=postgresql://postgres:change-me@127.0.0.1:5432/support_ops_checkpoint
```

依赖从 `pymysql` 迁移到 `psycopg[binary,pool]`，并加入 `langgraph-checkpoint-postgres`。MCP 仓储使用同步 Psycopg 和字典行；Agent 图使用 `AsyncPostgresSaver`。运行时通过唯一 `thread_id=run_id` 保存和恢复状态。单元测试使用 `InMemorySaver`，PostgreSQL 只用于显式集成测试和本地完整演示。

Checkpoint 初始化通过独立命令调用一次 `setup()`，不在每张工单执行时迁移数据库。项目不自行实现 Checkpoint 表、版本和 pending writes 协议。

## MCP PostgreSQL 迁移

业务 SQL 全部改为 PostgreSQL 方言和小写 `snake_case` 标识符：`TIMESTAMPTZ`、Identity 主键、`ON CONFLICT`、`ILIKE` 和 PostgreSQL interval。现有工单、客户、订单、订阅、内部备注和退款草稿能力保持不变。

MCP 服务仍是业务边界：查询类工具只返回当前资源作用域内的数据，写工具在服务端再次验证资源归属和 `operation_id`，不能只依赖 Agent 客户端的工具过滤。人工审批由 LangGraph Runtime 的 `interrupt()` 保证；方案 A 不实现独立身份系统和可跨服务验证的审批令牌，因此直接调用 MCP 绕过审批是明确记录的非生产限制。

## 人工审批与幂等

写工具调用前使用 LangGraph `interrupt()` 暂停。中断载荷包含 `action_id`、`operation_id`、工具名、参数摘要、请求 Agent 和审批原因。外部输入支持 `approve`、`reject`，方案 A 不实现参数在线编辑。

恢复使用同一 `thread_id` 和 `Command(resume=...)`。`approve` 后才执行写工具；`reject` 作为 Observation 返回请求 Agent，由其修改回复或转人工。

所有写工具必须接受唯一 `operation_id`。业务数据库使用 `support_tool_operations` 记录工具名、资源、状态和结果；同一 `operation_id` 的重试返回首次结果，不重复创建备注、退款草稿或升级操作。中断前不得产生业务副作用。

## 错误处理

保留最大步骤、单工具超时和重复失败停止，并统一为结构化停止原因。可恢复的模型或 MCP 错误进行有限重试；资源不存在、权限拒绝和参数错误作为 Observation 返回 Agent；预算耗尽或持续无进展时返回部分结果并标记 `NEEDS_INPUT` 或 `FAILED`。Checkpoint 写入失败时禁止继续执行写工具。

## 评测设计

评测数据分为四组：

```text
evals/pipeline_cases.jsonl
evals/supervisor_cases.jsonl
evals/handoff_cases.jsonl
evals/debate_cases.jsonl
```

每组由单 Agent 和对应编排模式共同运行。公共效果指标包括任务完成、证据一致性、`must_do`、`must_not_do`、审批正确性和人工接管；公共成本指标包括 LLM 调用、输入/输出 Token、工具调用、总耗时和重试。场景指标分别补充 SOP 完整性、委派覆盖率、交接正确性与上下文保留、裁决对争议和风险的覆盖。

不同场景之间不直接宣称某种编排“全局更好”，只报告对应编排相对单 Agent 的效果增量与成本增量。

## 测试与验收

测试默认使用 Fake LLM、Fake MCP 和 `InMemorySaver`，覆盖 Agent Session 隔离、Skill 冲突、工具越权、结构化输出、停止条件、四种编排路由、审批暂停/拒绝/恢复和幂等重试。PostgreSQL 集成测试单独验证业务建表与种子、MCP 查询写入、`AsyncPostgresSaver` 恢复及进程重启后的审批继续。

完成标准：

1. 五种模式都包含真实 LLM 决策与 Observation 回流，而非硬编码角色输出。
2. 四种编排分别完成对应客服场景，单 Agent 可运行四组基线。
3. Agent 间不共享私有消息、Skill 或工具权限，交接不会继承发送方能力。
4. 五种模式都能通过 PostgreSQL Checkpoint 暂停和恢复。
5. 未批准的写工具不会产生业务副作用，重复恢复不会重复写入。
6. 最终结果可由确定性评测器验证证据、动作与审批边界。
7. README 提供 PostgreSQL 初始化、运行、审批恢复和四组配对评测命令，配置只包含占位凭据。
