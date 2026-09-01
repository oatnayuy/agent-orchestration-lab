"""多 Agent 角色到共享 Runtime 的适配测试。"""
from __future__ import annotations

import json
import unittest
from typing import Any

from runtime.agent_spec import AgentSpec
from runtime.mcp_client import ToolExecutionResult
from runtime.role_runner import RuntimeRoleRunner


class RoleChat:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> dict[str, Any]:
        self.messages = list(kwargs["messages"])
        return {
            "content": json.dumps(
                {
                    "customer_reply": "角色任务完成。",
                    "internal_note": "引用 T-1。",
                    "evidence": [{"id": "T-1", "type": "ticket"}],
                    "recommended_actions": [],
                    "requires_approval": False,
                    "finding": {"kind": "typed"},
                },
                ensure_ascii=False,
            ),
            "tool_calls": [],
        }


class NoopExecutor:
    def schemas(self, _allowed_tools: frozenset[str]) -> list[dict[str, Any]]:
        return []

    async def execute(
        self,
        _tool_name: str,
        _arguments: dict[str, Any],
        _state: dict[str, Any],
    ) -> ToolExecutionResult:
        raise AssertionError("不应调用工具")


class RoleRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_runs_role_in_its_own_session_with_structured_task_context(self) -> None:
        chat = RoleChat()
        runner = RuntimeRoleRunner(chat_fn=chat, tool_executor=NoopExecutor())
        spec = AgentSpec(
            name="policy_agent",
            description="政策判断",
            system_prompt="只输出结构化结果",
            allowed_tools=frozenset(),
        )

        state = await runner(
            spec=spec,
            run_id="run-role",
            ticket_id="T-1",
            task="判断政策",
            verified_evidence=[{"id": "T-1", "type": "ticket"}],
            context={"facts": ["已核验"]},
            session_id="run-role:policy:0",
        )

        self.assertEqual(state["result"]["agent_name"], "policy_agent")
        user_content = "\n".join(
            str(message.get("content", ""))
            for message in chat.messages
            if message.get("role") == "user"
        )
        self.assertIn("判断政策", user_content)
        self.assertIn("已核验", user_content)
        self.assertNotIn("messages", json.dumps(state["result"], ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
