# Agent Orchestration Lab

Agent Orchestration Lab compares a single customer support agent with four multi-agent workflows built with LangGraph. Each comparison uses the same support tickets and model. The agents access ticket, customer, and order data through the Model Context Protocol (MCP).

For example, a customer reports a duplicate charge. The single agent investigates the ticket and can request approval to create a refund draft. The pipeline assigns evidence verification, policy assessment, drafting, and review to separate roles. Compare the evidence each response cites, the actions it proposes, and the model calls, tool calls, tokens, and time each run requires.

## Scenarios

| Mode | Sample ticket | Workflow |
| --- | --- | --- |
| [Single agent](agents/single_agent.py) · `agent` | Any ticket below | Retrieves the ticket, loads skills by category and risk, and limits tool access to verified customer and order records. |
| [Fixed pipeline](agents/pipeline.py) · `pipeline` | `T-PIPELINE` · Duplicate charge | Verifies the evidence, applies the refund policy, drafts a response, and reviews it. The default limit is two revisions. |
| [Dynamic delegation](agents/supervisor.py) · `supervisor` | `T-SUPERVISOR` · Unexpected charge after a suspicious login | A supervisor selects the specialists needed to investigate the case. |
| [Specialist handoff](agents/handoff.py) · `handoff` | `T-HANDOFF` · Upgrade unavailable and customer considering cancellation | Specialists transfer the outstanding issue and supporting evidence in a structured handoff. |
| [Multi-agent debate](agents/debate.py) · `debate` | `T-DEBATE` · Large refund request on a flagged account | Specialists assess customer interests, refund policy, and account risk. An adjudicator weighs the assessments. |

## Offline tests

Use Python 3.12 or later and `uv`. Run the following commands from the repository root. The default tests use mock models, simulated MCP tools, and in-memory checkpoints. They require no API key or PostgreSQL server.

```bash
uv sync --frozen
uv run --frozen python -m unittest discover -s tests -v
uv run --frozen python -m compileall -q agents domain runtime mcp_server evals tests app.py config.py
```

The [integration test](tests/test_checkpoint_integration.py) runs only when both `SUPPORT_OPS_TEST_POSTGRES_DSN` and `LANGGRAPH_TEST_CHECKPOINT_DSN` are set. It checks connectivity to the designated test databases and initializes the checkpoint tables. The offline tests cover neither live model behavior nor database integration.

## Run a local comparison

### 1. Configure the model and databases

If `.env` does not exist, copy [.env.example](.env.example) to `.env`. Set `DEEPSEEK_API_KEY`, `DEEPSEEK_BASE_URL`, and `MODEL` for an OpenAI-compatible endpoint that supports tool calls. Leave `LANGFUSE_ENABLED=false` unless you use Langfuse.

Use two separate PostgreSQL databases. Set both connection strings in `.env` and replace the password placeholders.

| Environment variable | Example database | Contents |
| --- | --- | --- |
| `SUPPORT_OPS_POSTGRES_DSN` | `support_ops` | Sample tickets, orders, and records created by approved actions |
| `LANGGRAPH_CHECKPOINT_POSTGRES_DSN` | `support_ops_checkpoint` | LangGraph state for resuming runs after approval decisions |

Use dedicated databases for this experiment. The seed script updates existing sample records with matching IDs. The commands below assume a local PostgreSQL server on its default port and a `postgres` user. Skip the corresponding `createdb` command for any database that already exists.

```bash
createdb -h 127.0.0.1 -U postgres support_ops
createdb -h 127.0.0.1 -U postgres support_ops_checkpoint
psql -h 127.0.0.1 -U postgres -d support_ops -v ON_ERROR_STOP=1 \
  -f mcp_server/schema.sql -f mcp_server/seed.sql
uv run --frozen python -m runtime.checkpoint --setup
```

### 2. Run both modes on the same ticket

The [CLI](app.py) starts a local FastMCP server over standard input and output. The following commands call the configured model. Use the sample data.

```bash
uv run --frozen python app.py T-PIPELINE --mode agent
uv run --frozen python app.py T-PIPELINE --mode pipeline
```

Compare `result`, `trace`, `diagnostics`, and `metrics` in the two outputs. In pipeline mode, `diagnostics` includes the review and the number of revisions.

To explore other scenarios, select a different ticket and mode. The optional `--request` argument adds a customer request.

```bash
uv run --frozen python app.py T-SUPERVISOR --mode supervisor
uv run --frozen python app.py T-HANDOFF --mode handoff
uv run --frozen python app.py T-DEBATE --mode debate
uv run --frozen python app.py T-PIPELINE --mode agent --request "Verify the duplicate charge and prepare a draft refund request."
```

The single agent receives `--request` as a user message. The four multi-agent workflows pass it to each role as structured context, keeping user input separate from the system prompt.

### 3. Approve or reject a pending action

The four pipeline roles can investigate a ticket and recommend actions. They have no write access. In `agent` mode, the runtime pauses when the model requests a refund draft, an internal note, or a ticket escalation. The response includes the status `waiting_approval`, a `run_id`, and the proposed `pending_action`.

Review the action and its arguments. Keep the same ticket and mode, replace `run_xxx` with the returned `run_id`, and run **one** of the following commands.

```bash
uv run --frozen python app.py T-PIPELINE --mode agent --resume run_xxx --approve
uv run --frozen python app.py T-PIPELINE --mode agent --resume run_xxx --reject
```

The [runtime](runtime/agent_runtime.py) derives an `operation_id` from the run ID, role name, and tool call ID. The [repository layer](mcp_server/repository.py) saves the business record and operation result in a single transaction. A retry of the same operation can reuse the recorded result. Creating a refund draft does not transfer funds.

## Paired evaluation

Each of the [four evaluation suites](evals/) contains three cases. Run the single-agent baseline and the corresponding workflow on the same cases with the same model.

For the pipeline suite, the first two commands call the model using each case's `input` as the customer request. The third command reads the saved results and pairs them by `case_id`.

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

The [evaluator](evals/evaluators.py) checks recommended actions, supporting evidence, approval flags, and prohibited claims. In the [report](evals/runner.py), `delta` is the workflow value minus the single-agent baseline. If a metric is missing for any case, its mean for that mode and the corresponding difference are `null`. Check `metric_samples` for the number of valid observations.

Each suite covers one scenario. Inspect individual cases before drawing conclusions about the relative performance of the workflows.

## Scope and limitations

- [Role definitions](runtime/agent_spec.py), the [skill registry](skills/registry/), workflow rules, and resource permissions determine which tools each role can use. Each role maintains an independent session and shares evidence and conclusions through structured context.
- The LangGraph runtime enforces human approval. Direct MCP calls bypass this step. The local experiment lacks production authentication, tenant isolation, and server-side verification of approval credentials.
- The implementation covers orchestration, tool calls, and checkpoint recovery. Long-term memory, task queues, and a full observability platform are outside its scope.
- Keep real customer tickets, credentials, audit logs, and raw evaluation results out of version control.
