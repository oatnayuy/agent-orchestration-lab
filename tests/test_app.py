"""异步 CLI 参数、RunEnvelope 与恢复控制测试。"""
from __future__ import annotations

import unittest
import json
from collections import deque
from contextlib import redirect_stderr
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from app import MODES, envelope_from_state, main, make_run_id, parse_args, run_mode
from runtime.checkpoint import memory_checkpointer
from runtime.mcp_client import ToolExecutionResult


def _complete_result(**extra: Any) -> dict[str, Any]:
    return {
        "customer_reply": "已处理。",
        "internal_note": "引用 T-REQUEST。",
        "evidence": [{"id": "T-REQUEST", "type": "ticket"}],
        "recommended_actions": [],
        "requires_approval": False,
        **extra,
    }


class CaptureRoleRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **call: Any) -> dict[str, Any]:
        self.calls.append(call)
        role = call["spec"].name
        context = call.get("context") or {}
        result = _complete_result()
        if role == "evidence_agent":
            return {
                "result": result,
                "evidence": [{"id": "T-REQUEST", "type": "ticket"}],
                "metrics": {"model_calls": 1},
            }
        if role == "supervisor_agent":
            completed = context.get("completed_agents", [])
            target = (
                "security_specialist"
                if not completed
                else "billing_specialist"
                if completed == ["security_specialist"]
                else "synthesis"
            )
            result["route"] = {"next_agent": target, "reason": "测试路由", "task": "处理"}
        elif role == "reviewer_agent":
            result["review"] = {"approved": True, "issues": []}
        elif role in {"technical_specialist", "billing_specialist"}:
            target = "billing_specialist" if role == "technical_specialist" else "retention_specialist"
            result.update(
                {
                    "status": "handoff",
                    "handoff": {
                        "to_agent": target,
                        "facts": [{"ticket_id": "T-REQUEST"}],
                        "evidence": [{"id": "T-REQUEST", "type": "ticket"}],
                        "unresolved_work": ["继续处理"],
                        "reason": "测试交接",
                    },
                }
            )
        elif context.get("position_key"):
            result["position"] = {
                "claims": [],
                "evidence_ids": ["T-REQUEST"],
                "risks": [],
                "material_conflicts": [],
            }
        elif role == "judge_agent":
            result["verdict"] = {"addressed_conflicts": []}
        return {"result": result, "metrics": {"model_calls": 1}}


class CaptureAgentBuilder:
    def __init__(self) -> None:
        self.graph_input: dict[str, Any] | None = None

    def compile(self, **_kwargs: Any) -> "CaptureAgentBuilder":
        return self

    async def ainvoke(self, graph_input: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        self.graph_input = graph_input
        return {**graph_input, "result": _complete_result(), "metrics": {}}


class ApprovalChat:
    def __init__(self) -> None:
        self.responses = deque(
            [
                self._tool("get_ticket", {"ticket_id": "T-REQUEST"}, "read-ticket"),
                self._tool(
                    "mark_ticket_escalated",
                    {"ticket_id": "T-REQUEST", "reason": "账号风险"},
                    "write-escalation",
                ),
                {"content": json.dumps(_complete_result(), ensure_ascii=False), "tool_calls": []},
            ]
        )

    @staticmethod
    def _tool(name: str, arguments: dict[str, Any], call_id: str) -> dict[str, Any]:
        return {
            "content": "",
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
            ],
        }

    async def __call__(self, **_kwargs: Any) -> dict[str, Any]:
        return self.responses.popleft()


class ApprovalExecutor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def schemas(self, allowed_tools: frozenset[str]) -> list[dict[str, Any]]:
        return [
            {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
            for name in sorted(allowed_tools)
        ]

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        _state: dict[str, Any],
    ) -> ToolExecutionResult:
        self.calls.append((tool_name, arguments))
        payload = (
            {"id": "T-REQUEST", "customer_id": "C-REQUEST", "category": "security"}
            if tool_name == "get_ticket"
            else {"id": "T-REQUEST", "status": "escalated"}
        )
        return ToolExecutionResult(json.dumps(payload), executed=True, succeeded=True)


class AppTests(unittest.TestCase):
    def test_cli_accepts_five_modes_and_explicit_run_id(self) -> None:
        self.assertEqual(
            MODES,
            ("pipeline", "supervisor", "handoff", "debate", "agent"),
        )
        for mode in MODES:
            args = parse_args(
                ["T-1", "--mode", mode, "--run-id", "run-fixed", "--request", "请核验"]
            )
            self.assertEqual(args.mode, mode)
            self.assertEqual(args.run_id, "run-fixed")
            self.assertEqual(args.request, "请核验")

    def test_approve_and_reject_are_mutually_exclusive_and_require_resume(self) -> None:
        with redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit):
                parse_args(["T-1", "--approve", "--reject", "--resume", "run-1"])
            with self.assertRaises(SystemExit):
                parse_args(["T-1", "--approve"])
            with self.assertRaises(SystemExit):
                parse_args(["T-1", "--resume", "run-1"])

        args = parse_args(["T-1", "--resume", "run-1", "--approve"])
        self.assertEqual(args.resume, "run-1")
        self.assertTrue(args.approve)

    def test_generated_run_id_and_checkpoint_setup_without_live_database(self) -> None:
        self.assertRegex(make_run_id(), r"^run_[0-9a-f]{32}$")
        settings = SimpleNamespace(postgres=SimpleNamespace(checkpoint_dsn="postgresql://test"))
        setup = AsyncMock()
        with (
            patch("sys.argv", ["app.py", "--setup-checkpoint"]),
            patch("app.load_settings", return_value=settings),
            patch("app.setup_postgres_checkpoint", setup),
            redirect_stdout(StringIO()),
        ):
            main()
        setup.assert_awaited_once_with("postgresql://test")

    def test_interrupt_state_becomes_waiting_approval_envelope(self) -> None:
        interrupt = type("Interrupt", (), {"value": {"tool_name": "append_internal_note"}})()

        envelope = envelope_from_state(
            {"__interrupt__": [interrupt], "metrics": {"model_calls": 2}, "trace": []},
            run_id="run-1",
            mode="agent",
            ticket_id="T-1",
        )

        self.assertEqual(envelope["status"], "waiting_approval")
        self.assertEqual(envelope["pending_action"]["tool_name"], "append_internal_note")
        self.assertEqual(envelope["run_id"], "run-1")

    def test_complete_state_becomes_common_envelope(self) -> None:
        envelope = envelope_from_state(
            {
                "result": {"status": "complete", "customer_reply": "ok"},
                "metrics": {"model_calls": 1},
                "review": {"approved": True, "issues": []},
                "revision_count": 1,
                "trace": [],
            },
            run_id="run-2",
            mode="pipeline",
            ticket_id="T-PIPELINE",
        )

        self.assertEqual(envelope["status"], "complete")
        self.assertEqual(envelope["scenario"], "standard_refund")
        self.assertEqual(envelope["result"]["customer_reply"], "ok")
        self.assertEqual(envelope["diagnostics"]["review"]["approved"], True)
        self.assertEqual(envelope["diagnostics"]["revision_count"], 1)


class AppIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_reaches_all_five_modes_without_entering_system_prompt(self) -> None:
        request = "请核验用户描述的重复扣费和账号风险。"
        agent_builder = CaptureAgentBuilder()
        with patch("app.build_single_agent_graph", return_value=agent_builder):
            envelope = await run_mode(
                mode="agent",
                ticket_id="T-REQUEST",
                run_id="run-request-agent",
                request=request,
                chat_fn=AsyncMock(),
                tool_executor=SimpleNamespace(),
                checkpointer=None,
            )
        self.assertEqual(envelope["status"], "complete")
        assert agent_builder.graph_input is not None
        system_text = "\n".join(
            str(message.get("content", ""))
            for message in agent_builder.graph_input["messages"]
            if message.get("role") == "system"
        )
        user_text = "\n".join(
            str(message.get("content", ""))
            for message in agent_builder.graph_input["messages"]
            if message.get("role") == "user"
        )
        self.assertNotIn(request, system_text)
        self.assertIn(request, user_text)

        for mode in ("pipeline", "supervisor", "handoff", "debate"):
            with self.subTest(mode=mode):
                role_runner = CaptureRoleRunner()
                with patch("app.RuntimeRoleRunner", return_value=role_runner):
                    envelope = await run_mode(
                        mode=mode,
                        ticket_id="T-REQUEST",
                        run_id=f"run-request-{mode}",
                        request=request,
                        chat_fn=AsyncMock(),
                        tool_executor=SimpleNamespace(),
                        checkpointer=None,
                    )
                self.assertEqual(envelope["status"], "complete")
                self.assertTrue(role_runner.calls)
                self.assertTrue(
                    all(call.get("context", {}).get("request") == request for call in role_runner.calls)
                )

    async def test_run_mode_agent_interrupt_resume_executes_approved_write_once(self) -> None:
        saver = memory_checkpointer()
        chat = ApprovalChat()
        executor = ApprovalExecutor()
        arguments = {
            "mode": "agent",
            "ticket_id": "T-REQUEST",
            "run_id": "run-approval-app",
            "request": "请升级这个安全工单。",
            "chat_fn": chat,
            "tool_executor": executor,
            "checkpointer": saver,
        }

        interrupted = await run_mode(**arguments)

        self.assertEqual(interrupted["status"], "waiting_approval")
        self.assertEqual(interrupted["run_id"], "run-approval-app")
        self.assertEqual(interrupted["pending_action"]["tool_name"], "mark_ticket_escalated")
        self.assertEqual([name for name, _ in executor.calls], ["get_ticket"])

        completed = await run_mode(**arguments, resume_decision="approve")

        self.assertEqual(completed["status"], "complete")
        write_calls = [call for call in executor.calls if call[0] == "mark_ticket_escalated"]
        self.assertEqual(len(write_calls), 1)
        self.assertRegex(write_calls[0][1]["operation_id"], r"^op_[0-9a-f]{32}$")


if __name__ == "__main__":
    unittest.main()
