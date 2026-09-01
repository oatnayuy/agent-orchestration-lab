"""专家自主 Handoff 编排测试。"""
from __future__ import annotations

import unittest
from collections import deque
from typing import Any

from agents.handoff import InvalidHandoffError, build_handoff_graph, validate_handoff_target


class HandoffRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.targets = deque(["billing_specialist", "retention_specialist", None])

    async def __call__(self, **request: Any) -> dict[str, Any]:
        self.calls.append(request)
        role = request["spec"].name
        target = self.targets.popleft()
        evidence = list(request.get("verified_evidence", [])) or [
            {"id": "T-HANDOFF", "type": "ticket"}
        ]
        result: dict[str, Any] = {
            "agent_name": role,
            "status": "complete" if target is None else "handoff",
            "customer_reply": f"{role} 完成",
            "internal_note": f"{role} 结论",
            "evidence": evidence,
            "recommended_actions": [],
            "requires_approval": False,
        }
        if target is not None:
            result["handoff"] = {
                "to_agent": target,
                "facts": [{"kind": role, "value": "已验证"}],
                "evidence": evidence,
                "unresolved_work": [f"交给 {target}"],
                "reason": "需要下一领域专家",
                "messages": ["不应被传递"],
                "allowed_tools": ["不应被传递"],
            }
        return {"result": result, "evidence": evidence, "metrics": {"model_calls": 1}}


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_transfers_structured_packet_and_recalculates_agent_capabilities(self) -> None:
        runner = HandoffRunner()
        graph = build_handoff_graph(role_runner=runner, max_handoffs=3)

        result = await graph.ainvoke(
            {
                "run_id": "run-handoff",
                "mode": "handoff",
                "scenario": "technical_subscription",
                "ticket_id": "T-HANDOFF",
                "active_agent": "technical_specialist",
                "evidence": [{"id": "T-HANDOFF", "type": "ticket"}],
                "handoff_count": 0,
                "visited_edges": [],
                "trace": [],
            },
            config={"recursion_limit": 20},
        )

        roles = [call["spec"].name for call in runner.calls]
        self.assertEqual(
            roles,
            ["technical_specialist", "billing_specialist", "retention_specialist"],
        )
        self.assertEqual(result["handoff_count"], 2)
        self.assertEqual(result["result"]["agent_name"], "retention_specialist")

        billing_packet = runner.calls[1]["handoff_packet"]
        self.assertEqual(billing_packet["from_agent"], "technical_specialist")
        self.assertEqual(billing_packet["to_agent"], "billing_specialist")
        self.assertTrue(
            {"messages", "prompt", "skills", "allowed_tools"}.isdisjoint(billing_packet)
        )

        specs = [call["spec"] for call in runner.calls]
        self.assertNotEqual(specs[0].skill_names, specs[1].skill_names)
        self.assertNotEqual(specs[1].allowed_tools, specs[2].allowed_tools)
        self.assertEqual(len({call["session_id"] for call in runner.calls}), 3)

    def test_rejects_invalid_handoff_target(self) -> None:
        with self.assertRaisesRegex(InvalidHandoffError, "不允许交接"):
            validate_handoff_target("technical_specialist", "root_shell")


if __name__ == "__main__":
    unittest.main()
