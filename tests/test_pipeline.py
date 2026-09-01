"""标准退款 Pipeline 多 Agent 编排测试。"""
from __future__ import annotations

import unittest
from typing import Any

from agents.pipeline import build_pipeline_graph


class PipelineRoleRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.review_count = 0

    async def __call__(self, **request: Any) -> dict[str, Any]:
        self.calls.append(request)
        role = request["spec"].name
        evidence = list(request.get("verified_evidence", []))
        base = {
            "agent_name": role,
            "status": "complete",
            "customer_reply": f"{role} 完成",
            "internal_note": f"{role} 结论",
            "evidence": evidence,
            "recommended_actions": [],
            "requires_approval": False,
        }
        if role == "evidence_agent":
            base["evidence"] = [
                {"id": "T-PIPELINE", "type": "ticket"},
                {"id": "O-PIPELINE", "type": "order"},
            ]
        elif role == "writer_agent":
            base["recommended_actions"] = [{"type": "draft_refund_request"}]
            base["requires_approval"] = True
        elif role == "reviewer_agent":
            self.review_count += 1
            base["review"] = {
                "approved": self.review_count >= 2,
                "issues": [] if self.review_count >= 2 else ["补充审批说明"],
            }
        return {"result": base, "evidence": base["evidence"], "metrics": {"model_calls": 1}}


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_agents_use_separate_sessions_and_bounded_revision(self) -> None:
        runner = PipelineRoleRunner()
        graph = build_pipeline_graph(role_runner=runner, max_revisions=2)

        result = await graph.ainvoke(
            {
                "run_id": "run-pipeline",
                "mode": "pipeline",
                "scenario": "standard_refund",
                "ticket_id": "T-PIPELINE",
                "evidence": [],
                "agent_results": {},
                "revision_count": 0,
                "trace": [],
            }
        )

        roles = [call["spec"].name for call in runner.calls]
        self.assertEqual(
            roles,
            [
                "evidence_agent",
                "policy_agent",
                "writer_agent",
                "reviewer_agent",
                "writer_agent",
                "reviewer_agent",
            ],
        )
        session_ids = [call["session_id"] for call in runner.calls]
        self.assertEqual(len(session_ids), len(set(session_ids)))
        policy_call = runner.calls[1]
        self.assertEqual(
            {item["id"] for item in policy_call["verified_evidence"]},
            {"T-PIPELINE", "O-PIPELINE"},
        )
        self.assertTrue(result["review"]["approved"])
        self.assertEqual(result["revision_count"], 1)
        self.assertTrue(result["result"]["requires_approval"])
        self.assertEqual(result["metrics"]["model_calls"], 6)
        for call in runner.calls:
            self.assertFalse(call["spec"].allowed_tools & {"draft_refund_request"})


if __name__ == "__main__":
    unittest.main()
