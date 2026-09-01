"""单 Agent 工具循环测试。"""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from typing import Any

from agents.tool_agent import run_tool_agent_loop


class StubAudit:
    def log(self, event: str, payload: dict[str, Any]) -> None:
        pass


class AlwaysGetTicketChat:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, **_: Any) -> SimpleNamespace:
        self.calls += 1
        tool_call = SimpleNamespace(
            id=f"call-{self.calls}",
            type="function",
            function=SimpleNamespace(
                name="get_ticket",
                arguments=json.dumps({"ticket_id": "T-1001"}),
            ),
        )
        message = SimpleNamespace(content=None, tool_calls=[tool_call])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class FailingMcpSession:
    def __init__(self) -> None:
        self.calls = 0

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> SimpleNamespace:
        self.calls += 1
        return SimpleNamespace(
            structuredContent=None,
            content=[SimpleNamespace(type="text", text="MySQL connection refused")],
            isError=True,
        )


class ThreeGetTicketsThenFinalChat:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, **_: Any) -> SimpleNamespace:
        self.calls += 1
        if self.calls <= 3:
            tool_call = SimpleNamespace(
                id=f"call-{self.calls}",
                type="function",
                function=SimpleNamespace(
                    name="get_ticket",
                    arguments=json.dumps({"ticket_id": "T-1001"}),
                ),
            )
            message = SimpleNamespace(content=None, tool_calls=[tool_call])
        else:
            message = SimpleNamespace(content="已完成工单处理。", tool_calls=[])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class FailSuccessFailMcpSession:
    def __init__(self) -> None:
        self.calls = 0

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> SimpleNamespace:
        self.calls += 1
        if self.calls == 2:
            return SimpleNamespace(
                structuredContent={
                    "result": {
                        "id": "T-1001",
                        "customer_id": "C-1001",
                        "category": "general",
                    }
                },
                content=[],
                isError=False,
            )
        return SimpleNamespace(
            structuredContent=None,
            content=[SimpleNamespace(type="text", text="MySQL connection refused")],
            isError=True,
        )


class ToolAgentLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_repeated_identical_tool_failure_stops_early(self) -> None:
        session = FailingMcpSession()
        chat = AlwaysGetTicketChat()
        tools = [
            SimpleNamespace(
                name="get_ticket",
                description="按 ID 查询客服工单",
                inputSchema={
                    "type": "object",
                    "properties": {"ticket_id": {"type": "string"}},
                    "required": ["ticket_id"],
                },
            )
        ]

        with self.assertRaisesRegex(RuntimeError, "get_ticket.*连续 2 次失败"):
            await run_tool_agent_loop(
                ticket_id="T-1001",
                session=session,
                mcp_tools=tools,
                chat_fn=chat,
                max_steps=6,
                audit=StubAudit(),
            )

        self.assertEqual(session.calls, 2)
        self.assertEqual(chat.calls, 2)

    async def test_success_resets_identical_failure_streak(self) -> None:
        session = FailSuccessFailMcpSession()
        chat = ThreeGetTicketsThenFinalChat()
        tools = [
            SimpleNamespace(
                name="get_ticket",
                description="按 ID 查询客服工单",
                inputSchema={
                    "type": "object",
                    "properties": {"ticket_id": {"type": "string"}},
                    "required": ["ticket_id"],
                },
            )
        ]

        result = await run_tool_agent_loop(
            ticket_id="T-1001",
            session=session,
            mcp_tools=tools,
            chat_fn=chat,
            max_steps=6,
            audit=StubAudit(),
        )

        self.assertEqual(result["final_text"], "已完成工单处理。")
        self.assertEqual(result["steps"], 4)
        self.assertEqual(session.calls, 3)


if __name__ == "__main__":
    unittest.main()
