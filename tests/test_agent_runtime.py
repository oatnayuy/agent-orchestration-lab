"""共享 Agent Subgraph 测试。"""
from __future__ import annotations

import json
import unittest
from collections import deque
from typing import Any

from runtime.agent_runtime import build_agent_subgraph, initial_agent_state
from runtime.agent_spec import AgentSpec
from runtime.checkpoint import memory_checkpointer
from runtime.mcp_client import ToolExecutionResult


class FakeChat:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = deque(responses)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.responses.popleft()


class FakeToolExecutor:
    def __init__(self, results: dict[str, ToolExecutionResult]) -> None:
        self.results = results
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def schemas(self, allowed_tools: frozenset[str]) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {"name": name, "description": "", "parameters": {"type": "object"}},
            }
            for name in sorted(allowed_tools)
        ]

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        state: dict[str, Any],
    ) -> ToolExecutionResult:
        self.calls.append((tool_name, arguments, state["agent_name"]))
        return self.results[tool_name]


def tool_call_response(name: str, arguments: dict[str, Any], call_id: str = "call-1") -> dict:
    return {
        "content": "",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
    }


def final_response(ticket_id: str) -> dict:
    return {
        "content": json.dumps(
            {
                "customer_reply": "已核对工单，将继续处理。",
                "internal_note": f"已读取 {ticket_id}",
                "evidence": [{"id": ticket_id, "type": "ticket"}],
                "recommended_actions": [],
                "requires_approval": False,
            },
            ensure_ascii=False,
        ),
        "tool_calls": [],
        "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
    }


class AgentRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_decide_tool_observe_decide_finish_and_collect_evidence(self) -> None:
        chat = FakeChat(
            [
                tool_call_response("get_ticket", {"ticket_id": "T-PIPELINE"}),
                final_response("T-PIPELINE"),
            ]
        )
        executor = FakeToolExecutor(
            {
                "get_ticket": ToolExecutionResult(
                    observation=json.dumps(
                        {"id": "T-PIPELINE", "customer_id": "C-PIPELINE"}
                    ),
                    executed=True,
                    succeeded=True,
                )
            }
        )
        spec = AgentSpec(
            name="triage",
            description="分诊",
            system_prompt="必须基于证据输出 JSON",
            allowed_tools=frozenset({"get_ticket"}),
        )
        graph = build_agent_subgraph(spec, chat_fn=chat, tool_executor=executor).compile(
            checkpointer=memory_checkpointer()
        )

        result = await graph.ainvoke(
            initial_agent_state(spec, "run-1", "T-PIPELINE"),
            config={"configurable": {"thread_id": "run-1:triage"}},
        )

        self.assertEqual([call[0] for call in executor.calls], ["get_ticket"])
        self.assertEqual(result["result"]["customer_reply"], "已核对工单，将继续处理。")
        self.assertEqual(result["evidence"][0]["id"], "T-PIPELINE")
        self.assertEqual(result["metrics"]["model_calls"], 2)
        self.assertEqual(result["metrics"]["total_tokens"], 45)
        self.assertEqual(result["metrics"]["tool_calls"], 1)
        self.assertEqual(result["metrics"]["stop_reason"], "complete")

    async def test_sessions_with_different_thread_ids_do_not_share_messages(self) -> None:
        spec = AgentSpec(
            name="isolated",
            description="隔离测试",
            system_prompt="输出 JSON",
            allowed_tools=frozenset(),
        )
        chat = FakeChat([final_response("T-A"), final_response("T-B")])
        executor = FakeToolExecutor({})
        checkpointer = memory_checkpointer()
        graph = build_agent_subgraph(spec, chat_fn=chat, tool_executor=executor).compile(
            checkpointer=checkpointer
        )

        first = await graph.ainvoke(
            initial_agent_state(
                spec,
                "run-a",
                "T-A",
                verified_evidence=[{"id": "T-A", "type": "ticket"}],
            ),
            config={"configurable": {"thread_id": "run-a:isolated"}},
        )
        second = await graph.ainvoke(
            initial_agent_state(
                spec,
                "run-b",
                "T-B",
                verified_evidence=[{"id": "T-B", "type": "ticket"}],
            ),
            config={"configurable": {"thread_id": "run-b:isolated"}},
        )

        first_text = json.dumps(first["messages"], ensure_ascii=False)
        second_text = json.dumps(second["messages"], ensure_ascii=False)
        self.assertIn("T-A", first_text)
        self.assertNotIn("T-B", first_text)
        self.assertIn("T-B", second_text)
        self.assertNotIn("T-A", second_text)

    async def test_malformed_final_becomes_validation_observation_then_stops(self) -> None:
        spec = AgentSpec(
            name="writer",
            description="回复",
            system_prompt="输出 JSON",
            allowed_tools=frozenset(),
            max_steps=1,
        )
        graph = build_agent_subgraph(
            spec,
            chat_fn=FakeChat([{"content": "not-json", "tool_calls": []}]),
            tool_executor=FakeToolExecutor({}),
        ).compile()

        result = await graph.ainvoke(initial_agent_state(spec, "run-bad", "T-BAD"))

        self.assertEqual(result["result"]["status"], "stopped")
        self.assertEqual(result["metrics"]["stop_reason"], "max_steps")
        validation = [
            item for item in result["observations"] if item["tool"] == "__final_validation__"
        ]
        self.assertEqual(len(validation), 1)
        self.assertFalse(validation[0]["succeeded"])

    async def test_repeated_identical_tool_failure_stops_without_third_model_call(self) -> None:
        failure = ToolExecutionResult(
            observation="工具 get_ticket 调用失败：数据库不可用。",
            executed=True,
            succeeded=False,
        )
        chat = FakeChat(
            [
                tool_call_response("get_ticket", {"ticket_id": "T-FAIL"}, "fail-1"),
                tool_call_response("get_ticket", {"ticket_id": "T-FAIL"}, "fail-2"),
            ]
        )
        spec = AgentSpec(
            name="failure_guard",
            description="失败保护",
            system_prompt="先查询工单",
            allowed_tools=frozenset({"get_ticket"}),
        )
        graph = build_agent_subgraph(
            spec,
            chat_fn=chat,
            tool_executor=FakeToolExecutor({"get_ticket": failure}),
        ).compile()

        result = await graph.ainvoke(initial_agent_state(spec, "run-fail", "T-FAIL"))

        self.assertEqual(result["result"]["status"], "stopped")
        self.assertEqual(result["metrics"]["stop_reason"], "repeated_tool_failure")
        self.assertEqual(len(chat.calls), 2)


if __name__ == "__main__":
    unittest.main()
