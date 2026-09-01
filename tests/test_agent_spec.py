"""Agent 能力隔离测试。"""
from __future__ import annotations

import unittest
from dataclasses import fields

from domain.models import HandoffPacket
from runtime.agent_spec import (
    AgentSpec,
    CapabilityConflictError,
    ResourceScope,
    resolve_tools,
)
from runtime.skills import SkillBundle


class AgentSpecTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow_tools = frozenset(
            {
                "get_ticket",
                "get_customer",
                "list_customer_orders",
                "get_refund_policy",
                "draft_refund_request",
            }
        )
        self.scope = ResourceScope(
            ticket_id="T-PIPELINE",
            customer_id="C-PIPELINE",
            allowed_order_ids=frozenset({"O-PIPELINE"}),
            allowed_tools=self.workflow_tools,
        )
        self.refund_bundle = SkillBundle(
            names=["refund-review"],
            descriptions=["退款核验"],
            prompt="只创建退款草稿",
            allowed_tools=frozenset(
                {"get_ticket", "get_customer", "list_customer_orders", "get_refund_policy"}
            ),
        )

    def test_skill_requests_are_intersected_with_role_workflow_and_scope(self) -> None:
        billing_spec = AgentSpec(
            name="billing",
            description="账务专家",
            system_prompt="核验账务事实",
            skill_names=("refund-review",),
            allowed_tools=frozenset(
                {
                    "get_ticket",
                    "get_customer",
                    "list_customer_orders",
                    "get_refund_policy",
                    "draft_refund_request",
                }
            ),
            denied_tools=frozenset({"draft_refund_request"}),
        )

        resolved = resolve_tools(
            billing_spec,
            self.refund_bundle,
            self.workflow_tools,
            self.scope,
        )

        self.assertEqual(
            resolved,
            frozenset({"get_ticket", "get_customer", "list_customer_orders", "get_refund_policy"}),
        )

    def test_skill_cannot_expand_the_role_capability_ceiling(self) -> None:
        security_spec = AgentSpec(
            name="security",
            description="安全专家",
            system_prompt="处理安全事件",
            skill_names=("security-escalation",),
            allowed_tools=frozenset({"get_ticket", "get_customer"}),
        )

        with self.assertRaisesRegex(CapabilityConflictError, "Skill 请求了角色未授权工具"):
            resolve_tools(
                security_spec,
                self.refund_bundle,
                self.workflow_tools,
                self.scope,
            )

    def test_handoff_packet_has_no_private_agent_state_fields(self) -> None:
        field_names = {item.name for item in fields(HandoffPacket)}

        self.assertTrue({"facts", "evidence", "unresolved_work"} <= field_names)
        self.assertTrue(
            {"messages", "prompt", "skills", "skill_names", "tools", "allowed_tools"}.isdisjoint(
                field_names
            )
        )


if __name__ == "__main__":
    unittest.main()
