# Repository Guidelines

## 项目结构与模块组织

本仓库是基于 Python 3.12、LangGraph、PostgreSQL 和 MCP 的客服 Agent 学习实验。`app.py` 是异步 CLI；`agents/` 包含单 Agent 及四类编排；`runtime/` 封装 Agent 循环、Checkpoint、MCP、权限和指标；`mcp_server/` 保存 FastMCP 服务与 SQL；`skills/registry/` 按角色隔离 Skills；`evals/` 保存四套配对数据。

## 构建、测试与本地开发

- `uv sync --frozen`：按 `uv.lock` 安装依赖，不更新锁文件。
- `uv run --frozen python app.py T-PIPELINE --mode pipeline`：运行标准退款 SOP；也可选择 `supervisor`、`handoff`、`debate`。
- `uv run --frozen python app.py T-PIPELINE --mode agent`：运行单 Agent 配对基线。
- `uv run --frozen python app.py T-PIPELINE --mode pipeline --request "请核对重复扣费"`：把补充请求传入单 Agent user message 或编排角色的结构化 context。
- `uv run --frozen python -m runtime.checkpoint --setup`：初始化独立的 Checkpoint 数据库表。
- `uv run --frozen python -m unittest discover -s tests -v`：运行离线测试。
- `uv run --frozen python -m compileall -q agents domain runtime mcp_server evals tests app.py config.py`：执行语法检查。

## 编码风格与命名约定

使用 4 空格缩进、类型注解和简短模块文档字符串。函数、变量、模块采用 `snake_case`，类采用 `PascalCase`，常量采用 `UPPER_SNAKE_CASE`。节点返回局部状态更新；当前无统一 lint，遵循邻近风格并保持导入清晰。

## 测试与评测

测试使用 `unittest`：文件为 `tests/test_<module>.py`，方法为 `test_<行为>`。异步图使用 `IsolatedAsyncioTestCase`、Fake LLM/MCP 和 `InMemorySaver`，不得访问网络或默认数据库。重点覆盖路由、Session 隔离、审批恢复、幂等和停止条件；契约变化时同步检查 `evals/*_cases.jsonl`。

四套评测分别用 `pipeline`、`supervisor`、`handoff`、`debate` 作为 `--suite`。实际执行顺序是：

```bash
uv run --frozen python -m evals.runner --suite pipeline --mode agent --run-suite --raw-output results/pipeline-agent.jsonl
uv run --frozen python -m evals.runner --suite pipeline --mode pipeline --run-suite --raw-output results/pipeline-orchestration.jsonl
uv run --frozen python -m evals.runner --suite pipeline --mode pipeline --results results/pipeline-orchestration.jsonl --agent-results results/pipeline-agent.jsonl
```

`--run-suite` 必须把每条 `case.input` 传给 `app.run_live(request=...)`，源 JSONL 不得被结果覆盖。

## 提交与 Pull Request

使用 Conventional Commits，例如 `feat(pipeline): 实现标准退款多 Agent SOP`。采用 `type(scope): 简短说明`，常用 `feat`、`fix`、`test`、`docs`、`refactor`。PR 说明目的、受影响模式、配置或数据库变更及验证命令；关联 issue，可见交互变化才附截图或日志。

## 安全与配置

从 `.env.example` 创建 `.env`，禁止提交密钥、密码或真实工单。业务数据使用 `SUPPORT_OPS_POSTGRES_DSN=postgresql://postgres:change-me@127.0.0.1:5432/support_ops`，Checkpoint 使用独立的 `LANGGRAPH_CHECKPOINT_POSTGRES_DSN=postgresql://postgres:change-me@127.0.0.1:5432/support_ops_checkpoint`；`change-me` 只能是文档占位符。先对业务库执行 `mcp_server/schema.sql`、`mcp_server/seed.sql`，再运行 `python -m runtime.checkpoint --setup` 初始化 Checkpoint 表。

五种模式都连接真实 Runtime；Agent 会话、Prompt、Skill 和权限互相隔离，跨角色只传结构化 context。退款、备注和升级只能在 `interrupt()` 批准后执行，并携带 Runtime 注入的 `operation_id`；Skill 不得放大 `AgentSpec` 权限。只有同时显式设置 `SUPPORT_OPS_TEST_POSTGRES_DSN` 与 `LANGGRAPH_TEST_CHECKPOINT_DSN` 才运行 PostgreSQL 集成测试，否则必须跳过且不得连接默认库。离线通过不代表真实模型或 PostgreSQL 已验证；直接调用 MCP 会绕过 Runtime 审批，属于非生产安全用法。
