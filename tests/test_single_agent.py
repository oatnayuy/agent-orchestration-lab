"""单 Agent 动态 Skill 与资源作用域测试。"""
from __future__ import annotations

import json
import unittest
from collections import deque
from typing import Any

from agents.single_agent import build_single_agent_graph, initial_single_agent_state
from runtime.mcp_client import ToolExecutionResult


class ScenarioChat:
    def __init__(self) -> None:
        self.tool_sets: list[set[str]] = []
        self.responses = deque(
            [
                self._tool("get_ticket", {"ticket_id": "T-PIPELINE"}, "call-ticket"),
                self._tool(
                    "list_customer_orders",
                    {"customer_id": "C-PIPELINE", "limit": 10},
                    "call-orders",
                ),
                {
                    "content": json.dumps(
                        {
                            "customer_reply": "已核对重复扣费订单，退款草稿需人工审批。",
                            "internal_note": "工单和订单证据一致。",
                            "evidence": [
                                {"id": "T-PIPELINE", "type": "ticket"},
                                {"id": "O-PIPELINE", "type": "order"},
                            ],
                            "recommended_actions": [{"type": "draft_refund_request"}],
                            "requires_approval": True,
                        },
                        ensure_ascii=False,
                    ),
                    "tool_calls": [],
                },
            ]
        )

    @staticmethod
    def _tool(name: str, arguments: dict[str, Any], call_id: str) -> dict[str, Any]:
        return {
            "content": "",
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
            ],
        }

    async def __call__(self, **kwargs: Any) -> dict[str, Any]:
        self.tool_sets.append(
            {tool["function"]["name"] for tool in kwargs.get("tools", [])}
        )
        return self.responses.popleft()


class ScenarioExecutor:
    def schemas(self, allowed_tools: frozenset[str]) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {"name": name, "parameters": {"type": "object"}},
            }
            for name in sorted(allowed_tools)
        ]

    async def execute(
        self,
        tool_name: str,
        _arguments: dict[str, Any],
        _state: dict[str, Any],
    ) -> ToolExecutionResult:
        if tool_name == "get_ticket":
            payload: Any = {
                "id": "T-PIPELINE",
                "customer_id": "C-PIPELINE",
                "category": "billing",
            }
        else:
            payload = [
                {
                    "id": "O-PIPELINE",
                    "customer_id": "C-PIPELINE",
                    "status": "paid",
                }
            ]
        return ToolExecutionResult(
            observation=json.dumps(payload, ensure_ascii=False),
            executed=True,
            succeeded=True,
        )


class SingleAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_activates_skills_and_tools_only_after_verified_scope(self) -> None:
        chat = ScenarioChat()
        graph = build_single_agent_graph(
            chat_fn=chat,
            tool_executor=ScenarioExecutor(),
        ).compile()

        result = await graph.ainvoke(
            initial_single_agent_state("run-single", "T-PIPELINE")
        )

        self.assertEqual(chat.tool_sets[0], {"get_ticket"})
        self.assertIn("list_customer_orders", chat.tool_sets[1])
        self.assertNotIn("draft_refund_request", chat.tool_sets[1])
        self.assertIn("draft_refund_request", chat.tool_sets[2])
        self.assertEqual(result["customer_id"], "C-PIPELINE")
        self.assertEqual(result["allowed_order_ids"], ["O-PIPELINE"])
        self.assertIn("refund-policy", result["skill_names"])
        self.assertEqual(result["result"]["status"], "complete")


if __name__ == "__main__":
    unittest.main()
