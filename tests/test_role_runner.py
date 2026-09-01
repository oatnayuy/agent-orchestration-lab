"""多 Agent 角色到共享 Runtime 的适配测试。"""
from __future__ import annotations

import json
import unittest
from collections import deque
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from runtime.agent_spec import AgentSpec
from runtime.checkpoint import memory_checkpointer
from runtime.mcp_client import ToolExecutionResult
from runtime.role_runner import RuntimeRoleRunner


class RoleChat:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> dict[str, Any]:
        self.messages = list(kwargs["messages"])
        return {
            "content": json.dumps(
                {
                    "customer_reply": "角色任务完成。",
                    "internal_note": "引用 T-1。",
                    "evidence": [{"id": "T-1", "type": "ticket"}],
                    "recommended_actions": [],
                    "requires_approval": False,
                    "finding": {"kind": "typed"},
                },
                ensure_ascii=False,
            ),
            "tool_calls": [],
        }


class NoopExecutor:
    def schemas(self, _allowed_tools: frozenset[str]) -> list[dict[str, Any]]:
        return []

    async def execute(
        self,
        _tool_name: str,
        _arguments: dict[str, Any],
        _state: dict[str, Any],
    ) -> ToolExecutionResult:
        raise AssertionError("不应调用工具")


class RoleRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_runs_role_in_its_own_session_with_structured_task_context(self) -> None:
        chat = RoleChat()
        runner = RuntimeRoleRunner(chat_fn=chat, tool_executor=NoopExecutor())
        spec = AgentSpec(
            name="policy_agent",
            description="政策判断",
            system_prompt="只输出结构化结果",
            allowed_tools=frozenset(),
        )

        state = await runner(
            spec=spec,
            run_id="run-role",
            ticket_id="T-1",
            task="判断政策",
            verified_evidence=[{"id": "T-1", "type": "ticket"}],
            context={"facts": ["已核验"]},
            session_id="run-role:policy:0",
        )

        self.assertEqual(state["result"]["agent_name"], "policy_agent")
        user_content = "\n".join(
            str(message.get("content", ""))
            for message in chat.messages
            if message.get("role") == "user"
        )
        self.assertIn("判断政策", user_content)
        self.assertIn("已核验", user_content)
        self.assertNotIn("messages", json.dumps(state["result"], ensure_ascii=False))

    async def test_nested_role_interrupt_propagates_and_resumes_once(self) -> None:
        responses = deque(
            [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "nested-write",
                            "type": "function",
                            "function": {
                                "name": "append_internal_note",
                                "arguments": json.dumps({"ticket_id": "T-1", "note": "复核"}),
                            },
                        }
                    ],
                },
                {
                    "content": json.dumps(
                        {
                            "customer_reply": "处理完成。",
                            "internal_note": "引用 T-1。",
                            "evidence": [{"id": "T-1", "type": "ticket"}],
                            "recommended_actions": [],
                            "requires_approval": False,
                        },
                        ensure_ascii=False,
                    ),
                    "tool_calls": [],
                },
            ]
        )

        async def chat(**_kwargs: Any) -> dict[str, Any]:
            return responses.popleft()

        class WriteExecutor(NoopExecutor):
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

            async def execute(
                self,
                _tool_name: str,
                arguments: dict[str, Any],
                _state: dict[str, Any],
            ) -> ToolExecutionResult:
                self.calls.append(arguments)
                return ToolExecutionResult("{}", executed=True, succeeded=True)

        saver = memory_checkpointer()
        executor = WriteExecutor()
        runner = RuntimeRoleRunner(chat_fn=chat, tool_executor=executor, checkpointer=saver)
        spec = AgentSpec(
            name="nested_writer",
            description="嵌套审批",
            system_prompt="输出 JSON",
            allowed_tools=frozenset({"append_internal_note"}),
        )

        async def role_node(state: dict[str, Any]) -> dict[str, Any]:
            nested = await runner(
                spec=spec,
                run_id=state["run_id"],
                ticket_id="T-1",
                task="追加备注",
                verified_evidence=[{"id": "T-1", "type": "ticket"}],
                session_id="nested-role-session",
            )
            return {"result": nested.get("result")}

        outer_builder = StateGraph(dict)
        outer_builder.add_node("role", role_node)
        outer_builder.add_edge(START, "role")
        outer_builder.add_edge("role", END)
        outer = outer_builder.compile(checkpointer=saver)
        config = {"configurable": {"thread_id": "outer-session"}}

        interrupted = await outer.ainvoke({"run_id": "run-nested"}, config=config)
        self.assertIn("__interrupt__", interrupted)
        self.assertEqual(executor.calls, [])

        completed = await outer.ainvoke(
            Command(resume={"decision": "approve"}),
            config=config,
        )

        self.assertEqual(len(executor.calls), 1)
        self.assertEqual(completed["result"]["status"], "complete")


if __name__ == "__main__":
    unittest.main()
