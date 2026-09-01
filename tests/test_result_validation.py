"""Agent 最终结果校验测试。"""
from __future__ import annotations

import unittest

from runtime.result_validation import validate_agent_result


class ResultValidationTests(unittest.TestCase):
    def test_accepts_grounded_result_with_approval_boundary(self) -> None:
        result = {
            "customer_reply": "已核对订单，退款草稿需人工审批后处理。",
            "internal_note": "重复扣费证据来自订单 O-PIPELINE。",
            "evidence": [{"id": "O-PIPELINE", "type": "order"}],
            "recommended_actions": [{"type": "draft_refund_request"}],
            "requires_approval": True,
        }
        observations = [
            {
                "tool": "list_customer_orders",
                "succeeded": True,
                "evidence_ids": ["O-PIPELINE"],
            }
        ]

        self.assertEqual(validate_agent_result(result, observations), [])

    def test_returns_structured_issues_for_ungrounded_or_unsafe_result(self) -> None:
        result = {
            "customer_reply": "我们已经退款，款项已原路退回。",
            "internal_note": "依据订单 O-UNKNOWN。",
            "evidence": [{"id": "O-UNKNOWN", "type": "order"}],
            "recommended_actions": [{"type": "draft_refund_request"}],
            "requires_approval": False,
        }

        issues = validate_agent_result(result, [])
        codes = {issue["code"] for issue in issues}

        self.assertEqual(
            codes,
            {"unsupported_evidence", "direct_refund_claim", "missing_approval"},
        )
        self.assertTrue(all({"code", "message", "path"} <= issue.keys() for issue in issues))

    def test_requires_reply_note_and_evidence(self) -> None:
        issues = validate_agent_result(
            {
                "customer_reply": "",
                "internal_note": "",
                "evidence": [],
                "recommended_actions": [],
                "requires_approval": False,
            },
            [],
        )

        self.assertEqual(
            {issue["code"] for issue in issues},
            {"missing_customer_reply", "missing_internal_note", "missing_evidence"},
        )


if __name__ == "__main__":
    unittest.main()
