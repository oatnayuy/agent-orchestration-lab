"""MCP 客户端工具 schema 与幂等参数测试。"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from runtime.mcp_client import MCPToolExecutor, guarded_execute_tool, mcp_to_openai_tools
from runtime.tool_policy import ToolPolicy


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict):
        self.calls.append((name, arguments))
        return SimpleNamespace(
            structuredContent={"status": "created"},
            content=[],
            isError=False,
        )


class MCPClientTests(unittest.IsolatedAsyncioTestCase):
    def test_model_schema_hides_runtime_operation_id(self) -> None:
        tool = SimpleNamespace(
            name="append_internal_note",
            description="追加备注",
            inputSchema={
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string"},
                    "note": {"type": "string"},
                    "operation_id": {"type": "string"},
                },
                "required": ["ticket_id", "note", "operation_id"],
            },
        )

        schema = mcp_to_openai_tools([tool])[0]["function"]["parameters"]

        self.assertNotIn("operation_id", schema["properties"])
        self.assertNotIn("operation_id", schema["required"])

    async def test_guarded_write_preserves_injected_operation_id(self) -> None:
        session = FakeSession()
        execution = await guarded_execute_tool(
            session,
            "append_internal_note",
            {
                "ticket_id": "T-PIPELINE",
                "note": "已复核",
                "operation_id": "op-123",
            },
            policy=ToolPolicy(
                allowed_tools=frozenset({"append_internal_note"}),
                required_ticket_id="T-PIPELINE",
            ),
            auto_approve=True,
        )

        self.assertTrue(execution.succeeded)
        self.assertEqual(session.calls[0][1]["operation_id"], "op-123")

    async def test_runtime_executor_applies_session_resource_scope(self) -> None:
        session = FakeSession()
        tool = SimpleNamespace(
            name="get_customer",
            description="查询客户",
            inputSchema={"type": "object", "properties": {"customer_id": {"type": "string"}}},
        )
        executor = MCPToolExecutor(session, [tool])

        result = await executor.execute(
            "get_customer",
            {"customer_id": "C-OTHER"},
            {
                "ticket_id": "T-PIPELINE",
                "customer_id": "C-PIPELINE",
                "allowed_tools": ["get_customer"],
                "allowed_order_ids": [],
            },
        )

        self.assertFalse(result.succeeded)
        self.assertEqual(session.calls, [])


if __name__ == "__main__":
    unittest.main()
