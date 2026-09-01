"""LangGraph 写工具人工审批测试。"""
from __future__ import annotations

import json
import unittest
from collections import deque
from typing import Any

from langgraph.types import Command

from runtime.agent_runtime import build_agent_subgraph, initial_agent_state
from runtime.agent_spec import AgentSpec
from runtime.checkpoint import memory_checkpointer
from runtime.mcp_client import ToolExecutionResult


class ApprovalChat:
    def __init__(self) -> None:
        self.responses = deque(
            [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "write-call-1",
                            "type": "function",
                            "function": {
                                "name": "append_internal_note",
                                "arguments": json.dumps(
                                    {"ticket_id": "T-PIPELINE", "note": "人工复核"}
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": json.dumps(
                        {
                            "customer_reply": "工单已核对，后续动作以审批结果为准。",
                            "internal_note": "引用 T-PIPELINE。",
                            "evidence": [{"id": "T-PIPELINE", "type": "ticket"}],
                            "recommended_actions": [],
                            "requires_approval": False,
                        },
                        ensure_ascii=False,
                    ),
                    "tool_calls": [],
                },
            ]
        )

    async def __call__(self, **_kwargs: Any) -> dict[str, Any]:
        return self.responses.popleft()


class ApprovalExecutor:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def schemas(self, _allowed_tools: frozenset[str]) -> list[dict[str, Any]]:
        return []

    async def execute(
        self,
        _tool_name: str,
        arguments: dict[str, Any],
        _state: dict[str, Any],
    ) -> ToolExecutionResult:
        self.calls.append(arguments)
        return ToolExecutionResult(
            observation=json.dumps({"ticket_id": "T-PIPELINE", "status": "created"}),
            executed=True,
            succeeded=True,
        )


class ApprovalTests(unittest.IsolatedAsyncioTestCase):
    def _graph(self, executor: ApprovalExecutor):
        spec = AgentSpec(
            name="writer",
            description="写入测试",
            system_prompt="基于证据输出 JSON",
            allowed_tools=frozenset({"append_internal_note"}),
        )
        graph = build_agent_subgraph(
            spec,
            chat_fn=ApprovalChat(),
            tool_executor=executor,
        ).compile(checkpointer=memory_checkpointer())
        initial = initial_agent_state(
            spec,
            "run-approval",
            "T-PIPELINE",
            verified_evidence=[{"id": "T-PIPELINE", "type": "ticket"}],
        )
        return graph, initial

    async def test_reject_resumes_without_calling_write_tool(self) -> None:
        executor = ApprovalExecutor()
        graph, initial = self._graph(executor)
        config = {"configurable": {"thread_id": "approval-reject"}}

        interrupted = await graph.ainvoke(initial, config=config)
        self.assertIn("__interrupt__", interrupted)
        self.assertEqual(executor.calls, [])

        result = await graph.ainvoke(Command(resume={"decision": "reject"}), config=config)

        self.assertEqual(executor.calls, [])
        rejected = [item for item in result["observations"] if item["tool"] == "append_internal_note"]
        self.assertEqual(len(rejected), 1)
        self.assertFalse(rejected[0]["executed"])

    async def test_approve_injects_stable_operation_id_and_calls_once(self) -> None:
        executor = ApprovalExecutor()
        graph, initial = self._graph(executor)
        config = {"configurable": {"thread_id": "approval-approve"}}

        interrupted = await graph.ainvoke(initial, config=config)
        pending = interrupted["__interrupt__"][0].value
        self.assertEqual(pending["tool_name"], "append_internal_note")
        self.assertNotIn("operation_id", pending["arguments"])

        await graph.ainvoke(Command(resume={"decision": "approve"}), config=config)

        self.assertEqual(len(executor.calls), 1)
        self.assertRegex(executor.calls[0]["operation_id"], r"^op_[0-9a-f]{32}$")


if __name__ == "__main__":
    unittest.main()
