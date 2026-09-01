"""工具资源作用域策略测试。"""
from __future__ import annotations

import unittest

from runtime.tool_policy import ToolPolicy, ToolPolicyError, validate_tool_call


class ToolPolicyTests(unittest.TestCase):
    def test_similar_ticket_search_must_use_current_customer(self) -> None:
        policy = ToolPolicy(
            allowed_tools=frozenset({"search_similar_tickets"}),
            required_customer_id="C-1001",
        )

        with self.assertRaisesRegex(ToolPolicyError, "必须与当前客户"):
            validate_tool_call(
                "search_similar_tickets",
                {"customer_id": "C-OTHER", "query": "重复扣费"},
                policy,
            )

        call = validate_tool_call(
            "search_similar_tickets",
            {"customer_id": "C-1001", "query": "重复扣费"},
            policy,
        )
        self.assertEqual(call.arguments["customer_id"], "C-1001")


if __name__ == "__main__":
    unittest.main()
