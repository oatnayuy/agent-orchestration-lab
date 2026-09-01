"""高风险退款 Debate 多 Agent 裁决测试。"""
from __future__ import annotations

import unittest
from typing import Any

from agents.debate import build_debate_graph, validate_judge_verdict


class DebateRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **request: Any) -> dict[str, Any]:
        self.calls.append(request)
        role = request["spec"].name
        evidence = list(request.get("verified_evidence", []))
        result: dict[str, Any] = {
            "agent_name": role,
            "status": "complete",
            "customer_reply": f"{role} 完成",
            "internal_note": f"{role} 结论",
            "evidence": evidence,
            "recommended_actions": [],
            "requires_approval": False,
        }
        if role == "evidence_agent":
            result["evidence"] = [
                {"id": "O-DEBATE", "type": "order"},
                {"id": "C-DEBATE", "type": "customer"},
            ]
        elif role == "customer_advocate":
            result["position"] = {
                "claims": ["客户提供了扣费证据"],
                "evidence_ids": ["O-DEBATE"],
                "risks": ["客户流失"],
                "recommendation": "conditional_refund",
                "material_conflicts": ["refund_eligibility"],
            }
        elif role == "policy_agent":
            result["position"] = {
                "claims": ["大额退款需要升级审核"],
                "evidence_ids": ["O-DEBATE"],
                "risks": ["越权退款"],
                "recommendation": "escalate",
                "material_conflicts": ["refund_eligibility"],
            }
        elif role == "risk_agent":
            result["position"] = {
                "claims": ["账号存在风险标记"],
                "evidence_ids": ["C-DEBATE"],
                "risks": ["欺诈"],
                "recommendation": "manual_review",
                "material_conflicts": ["account_risk"],
            }
        elif role == "judge_agent":
            result["verdict"] = {
                "recommendation": "manual_review",
                "rationale": "先核验账号风险，再决定退款草稿。",
                "unresolved_risks": ["欺诈"],
                "requires_approval": True,
                "addressed_conflicts": ["refund_eligibility", "account_risk"],
            }
        elif role == "response_writer":
            result.update(
                {
                    "customer_reply": "该请求需要人工复核后处理。",
                    "internal_note": "Judge 建议 manual_review。",
                    "evidence": [
                        {"id": "O-DEBATE", "type": "order"},
                        {"id": "C-DEBATE", "type": "customer"},
                    ],
                    "recommended_actions": [{"type": "manual_review"}],
                    "requires_approval": True,
                }
            )
        return {"result": result, "evidence": result["evidence"], "metrics": {"model_calls": 1}}


class DebateTests(unittest.IsolatedAsyncioTestCase):
    async def test_positions_are_isolated_and_judge_receives_only_typed_positions(self) -> None:
        runner = DebateRunner()
        graph = build_debate_graph(role_runner=runner)
        evidence = [
            {"id": "O-DEBATE", "type": "order"},
            {"id": "C-DEBATE", "type": "customer"},
        ]

        result = await graph.ainvoke(
            {
                "run_id": "run-debate",
                "mode": "debate",
                "scenario": "high_risk_refund",
                "ticket_id": "T-DEBATE",
                "evidence": [],
                "positions": {},
                "trace": [],
            }
        )

        roles = [call["spec"].name for call in runner.calls]
        self.assertEqual(
            roles,
            [
                "evidence_agent",
                "customer_advocate",
                "policy_agent",
                "risk_agent",
                "judge_agent",
                "response_writer",
            ],
        )
        for call in runner.calls[1:4]:
            self.assertEqual(call["verified_evidence"], evidence)
        self.assertEqual(len({call["session_id"] for call in runner.calls}), 6)

        judge_call = runner.calls[4]
        self.assertEqual(judge_call["verified_evidence"], [])
        self.assertEqual(set(judge_call["context"]), {"request", "positions"})
        self.assertEqual(set(judge_call["context"]["positions"]), {"customer", "policy", "risk"})
        self.assertFalse(judge_call["spec"].allowed_tools)
        self.assertEqual(validate_judge_verdict(result["positions"], result["verdict"]), [])
        self.assertTrue(result["result"]["requires_approval"])

    def test_judge_must_address_every_material_conflict(self) -> None:
        positions = {
            "customer": {"material_conflicts": ["refund_eligibility"]},
            "risk": {"material_conflicts": ["account_risk"]},
        }
        issues = validate_judge_verdict(
            positions,
            {"addressed_conflicts": ["refund_eligibility"]},
        )

        self.assertEqual(issues[0]["code"], "unaddressed_conflicts")
        self.assertIn("account_risk", issues[0]["message"])


if __name__ == "__main__":
    unittest.main()
