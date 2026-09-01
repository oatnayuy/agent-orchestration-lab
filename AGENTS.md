# Repository Guidelines

## 项目结构与模块组织

本仓库是基于 Python 3.12、LangGraph 和 MCP 的客服运营 Copilot。`app.py` 是命令行入口，`config.py` 负责环境配置。`agents/` 包含 pipeline、supervisor、handoff、debate 四类协作图；`runtime/` 封装 LLM、MCP 客户端、技能加载、工具策略和审计；`domain/` 定义领域模型。`mcp_server/` 提供 FastMCP 服务、MySQL 仓储和 `schema.sql`；`skills/registry/` 保存运行时技能；`evals/` 保存确定性评测器与 JSONL 数据集。

## 构建、测试与本地开发

- `uv sync --frozen`：按 `uv.lock` 安装依赖，不更新锁文件。
- `uv run python app.py T-1001 --mode pipeline`：运行固定 SOP；也可使用 `supervisor`、`handoff` 或 `debate`。
- `uv run python app.py T-1001 --mode agent`：运行连接 Skills、LLM Tool Calling 与 MCP 的单 Agent 循环。
- `uv run python -m mcp_server.server --transport stdio`：以标准输入输出启动 MCP 服务；本地 HTTP 调试可改用 `--transport http --port 8770`。
- `uv run python -m unittest discover -s tests -v`：运行无需外部服务的完整测试套件。
- `uv run python -m compileall -q agents domain runtime mcp_server evals tests app.py config.py`：提交前执行基础语法检查。

## 编码风格与命名约定

使用 4 空格缩进、类型注解和简短模块文档字符串。函数、变量和模块采用 `snake_case`，类采用 `PascalCase`，常量采用 `UPPER_SNAKE_CASE`。节点函数应返回局部状态更新，避免隐式修改传入状态。当前未配置统一格式化或 lint 工具；修改时遵循邻近代码风格，并保持导入分组清晰。

## 测试与评测

测试使用标准库 `unittest`，文件命名为 `tests/test_<module>.py`，方法命名为 `test_<行为>`。涉及异步 Agent 循环时使用 `IsolatedAsyncioTestCase` 和 Fake LLM/MCP，保证测试不依赖网络、API Key 或 MySQL。优先覆盖路由条件、审批边界、停止条件和失败回退；结果结构变化时同步更新 `evals/dataset.jsonl`。

## 提交与 Pull Request

近期历史使用 Conventional Commits，例如 `feat(observability): 接入 Langfuse 第 3 层`。继续采用 `type(scope): 简短说明`，常用类型包括 `feat`、`fix`、`test`、`docs` 和 `refactor`。PR 应说明改动目的、影响的运行模式、配置或数据库变更，以及实际执行的验证命令；关联对应 issue。只有输出或交互发生可见变化时才附截图或示例日志。

## 安全与配置

从 `.env.example` 创建本地 `.env`，禁止提交 API Key、数据库密码或真实工单数据。涉及退款、内部备注和工单升级的工具必须保留“草稿或审批后执行”边界。
