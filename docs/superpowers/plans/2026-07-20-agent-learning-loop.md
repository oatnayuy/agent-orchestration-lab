# Agent Learning Loop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add one runnable single-Agent tool-calling loop that connects Skills, OpenAI-compatible tool calls, MCP execution, approval policy, role handoff boundaries, tests, and Chinese documentation.

**Architecture:** Keep the existing deterministic LangGraph modes as learning baselines. Add a focused `agent` mode whose pure loop is dependency-injected for tests and whose runtime adapter opens the existing MCP stdio server. Skills provide prompt text and an allowlist; tool observations can activate category-specific Skills. Handoff specialists expose distinct Skill and tool scopes without adding parallelism or persistence.

**Tech Stack:** Python 3.12, `unittest`, OpenAI-compatible Chat Completions, MCP Python SDK, LangGraph, `uv`.

---

### Task 1: Make Skills executable runtime context

**Files:**
- Modify: `runtime/skills.py`
- Modify: `agents/state.py`
- Modify: `agents/pipeline.py`
- Modify: `skills/registry/*/SKILL.md`
- Create: `tests/test_skills.py`

- [ ] **Step 1: Write failing tests**

Test that category/risk selects the expected Skill names, rendered prompts contain the Skill body, and the union of `allowed-tools` contains read tools plus the relevant approved write-tool name.

- [ ] **Step 2: Verify the tests fail**

Run: `.venv/bin/python -m unittest tests.test_skills -v`

Expected: import failures for the new selection and bundle helpers.

- [ ] **Step 3: Implement the minimal Skill bundle API**

Add a `SkillBundle` dataclass and these stable functions:

```python
def select_skill_names(category: str = "general", risk_level: str = "low") -> list[str]: ...
def load_skill_bundle(names: list[str]) -> SkillBundle: ...
```

`SkillBundle` must expose `names`, `descriptions`, `prompt`, and `allowed_tools`. Update pipeline state with `skill_instructions` and `allowed_tools`; keep concise descriptions in `policy_notes`.

- [ ] **Step 4: Add `allowed-tools` frontmatter**

SLA permits read-only context tools; refund policy adds `draft_refund_request`; security escalation adds `mark_ticket_escalated`; reply style grants no additional tools.

- [ ] **Step 5: Run the focused tests**

Run: `.venv/bin/python -m unittest tests.test_skills -v`

Expected: all Skill tests pass.

### Task 2: Implement the dependency-injected tool loop

**Files:**
- Create: `agents/tool_agent.py`
- Create: `tests/test_tool_agent.py`
- Modify: `runtime/mcp_client.py`

- [ ] **Step 1: Write failing loop tests**

Use fake OpenAI responses and a fake MCP session. Cover: `get_ticket` observation activates `refund-policy`, a second tool result is appended with role `tool`, the model can finish with text, max-step exhaustion raises a clear error, and a write tool is rejected when approval is false.

- [ ] **Step 2: Verify the tests fail**

Run: `.venv/bin/python -m unittest tests.test_tool_agent -v`

Expected: `agents.tool_agent` is missing.

- [ ] **Step 3: Implement the pure async loop**

Create:

```python
async def run_tool_agent_loop(
    *, ticket_id: str, session: Any, mcp_tools: list[Any],
    chat_fn: Callable[..., Any], auto_approve: bool = False,
    max_steps: int = 6,
) -> dict[str, Any]: ...
```

The loop must filter MCP schemas through the active Skill allowlist, pass tools to `chat_fn`, append assistant/tool messages, call `guarded_call_tool`, update Skills from a JSON `get_ticket` observation, record trace entries, and stop only on final text or the explicit step limit.

- [ ] **Step 4: Run the loop tests**

Run: `.venv/bin/python -m unittest tests.test_tool_agent -v`

Expected: all tool-loop tests pass.

### Task 3: Connect the loop to the real MCP stdio server

**Files:**
- Modify: `agents/tool_agent.py`
- Modify: `app.py`
- Create: `tests/test_app.py`

- [ ] **Step 1: Write failing CLI tests**

Assert that argument parsing accepts mode `agent`, `--max-steps`, and `--approve-write-tools` without contacting external services.

- [ ] **Step 2: Verify the tests fail**

Run: `.venv/bin/python -m unittest tests.test_app -v`

Expected: parser rejects `agent` or lacks the new flags.

- [ ] **Step 3: Add the MCP runtime adapter**

Use `StdioServerParameters(command=sys.executable, args=["-m", "mcp_server.server", "--transport", "stdio"])`, `stdio_client`, and `ClientSession`. Initialize the session, list tools, then call the pure loop.

- [ ] **Step 4: Add the CLI mode**

Route `--mode agent` through `asyncio.run`, retain all existing modes unchanged, and default write-tool approval to false.

- [ ] **Step 5: Run CLI tests and help smoke test**

Run: `.venv/bin/python -m unittest tests.test_app -v`

Run: `.venv/bin/python app.py --help`

Expected: tests pass and help lists the new mode and flags.

### Task 4: Give handoff specialists explicit capability boundaries

**Files:**
- Modify: `agents/handoff.py`
- Create: `tests/test_handoff.py`

- [ ] **Step 1: Write failing handoff tests**

Assert that billing and security specialists load different Skill names and expose different allowed write tools; retain rejection of invalid handoff targets.

- [ ] **Step 2: Verify the tests fail**

Run: `.venv/bin/python -m unittest tests.test_handoff -v`

Expected: specialist updates lack Skill/tool scope fields.

- [ ] **Step 3: Implement specialist capability scopes**

Reuse `select_skill_names` and `load_skill_bundle` inside specialist nodes. Add selected Skill names, full instructions, allowed tools, and concise policy descriptions to shared state before handing off to the writer.

- [ ] **Step 4: Run handoff and graph smoke tests**

Run: `.venv/bin/python -m unittest tests.test_handoff -v`

Run: `.venv/bin/python app.py T-1001 --mode handoff`

Expected: tests pass and the graph reaches an approved review result.

### Task 5: Document and verify the learning demo

**Files:**
- Create: `README.md`
- Create: `mcp_server/seed.sql`
- Modify: `AGENTS.md`

- [ ] **Step 1: Add repeatable demo data**

Create billing ticket `T-1001` with customer, order, and subscription context, plus security ticket `T-1002` with its customer context. Use `INSERT ... ON DUPLICATE KEY UPDATE` so the seed can be rerun.

- [ ] **Step 2: Write the Chinese README**

Document learning goals, architecture, exact setup, MySQL schema initialization, environment variables, five modes, the `agent` tool loop, approval behavior, Skills/MCP extension points, test commands, and the boundary between deterministic workflows and model-driven Agent behavior.

- [ ] **Step 3: Update contributor commands**

Add the `agent` run command and built-in `unittest` command to `AGENTS.md`.

- [ ] **Step 4: Run the complete test suite**

Run: `.venv/bin/python -m unittest discover -s tests -v`

Expected: all tests pass with no network, API key, or MySQL dependency.

- [ ] **Step 5: Run syntax and existing-mode verification**

Run: `.venv/bin/python -m compileall -q agents domain runtime mcp_server evals tests app.py config.py`

Run each deterministic mode with ticket `T-1001`.

Expected: compilation and all four baseline modes succeed.

- [ ] **Step 6: Review the final diff**

Confirm no secrets, generated logs, environment files, or unrelated files were added. Do not stage or commit unless the user separately asks.
