"""跨安全与账务 Supervisor 编排测试。"""
from __future__ import annotations

import unittest
from collections import deque
from typing import Any

from agents.supervisor import build_supervisor_graph, guard_supervisor_route


class SupervisorRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.routes = deque(["security_specialist", "billing_specialist", "synthesis"])

    async def __call__(self, **request: Any) -> dict[str, Any]:
        self.calls.append(request)
        role = request["spec"].name
        evidence = list(request.get("verified_evidence", []))
        result: dict[str, Any] = {
            "agent_name": role,
            "status": "complete",
            "customer_reply": f"{role} 完成",
            "internal_note": f"{role} 结论",
            "evidence": evidence or [{"id": "T-SUPERVISOR", "type": "ticket"}],
            "recommended_actions": [],
            "requires_approval": False,
        }
        if role == "supervisor_agent":
            target = self.routes.popleft()
            result["route"] = {"next_agent": target, "reason": "仍有跨域任务", "task": target}
        elif role == "reviewer_agent":
            result["review"] = {"approved": True, "issues": []}
        return {"result": result, "evidence": result["evidence"], "metrics": {"model_calls": 1}}


class SupervisorTests(unittest.IsolatedAsyncioTestCase):
    async def test_delegates_required_specialists_once_then_synthesizes_and_reviews(self) -> None:
        runner = SupervisorRunner()
        graph = build_supervisor_graph(role_runner=runner, max_delegations=4)

        result = await graph.ainvoke(
            {
                "run_id": "run-supervisor",
                "mode": "supervisor",
                "scenario": "cross_domain",
                "ticket_id": "T-SUPERVISOR",
                "evidence": [{"id": "T-SUPERVISOR", "type": "ticket"}],
                "completed_agents": [],
                "agent_results": {},
                "delegation_count": 0,
                "trace": [],
            },
            config={"recursion_limit": 30},
        )

        roles = [call["spec"].name for call in runner.calls]
        self.assertEqual(
            roles,
            [
                "supervisor_agent",
                "security_specialist",
                "supervisor_agent",
                "billing_specialist",
                "supervisor_agent",
                "synthesis_agent",
                "reviewer_agent",
            ],
        )
        self.assertEqual(result["completed_agents"], ["security_specialist", "billing_specialist"])
        self.assertTrue(result["review"]["approved"])
        self.assertEqual(result["result"]["agent_name"], "synthesis_agent")

    def test_guard_rejects_unavailable_or_completed_routes(self) -> None:
        unavailable = guard_supervisor_route(
            {"next_agent": "root_shell", "reason": "bad", "task": "bad"},
            completed_agents=frozenset(),
            delegation_count=0,
            max_delegations=4,
        )
        repeated = guard_supervisor_route(
            {"next_agent": "security_specialist", "reason": "repeat", "task": "repeat"},
            completed_agents=frozenset({"security_specialist"}),
            delegation_count=1,
            max_delegations=4,
        )

        self.assertEqual(unavailable["next_agent"], "synthesis")
        self.assertIn("不可用", unavailable["guard_reason"])
        self.assertEqual(repeated["next_agent"], "synthesis")
        self.assertIn("已完成", repeated["guard_reason"])


if __name__ == "__main__":
    unittest.main()
