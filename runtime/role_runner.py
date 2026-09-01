"""将多 Agent 角色调用适配到共享 Agent Runtime。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from langgraph.types import Command, interrupt

from runtime.agent_runtime import ChatFn, ToolExecutor, build_agent_subgraph, initial_agent_state
from runtime.agent_spec import AgentSpec

CUSTOMER_TOOLS = frozenset({"get_customer", "list_customer_orders", "get_subscription"})


@dataclass
class RuntimeRoleRunner:
    chat_fn: ChatFn
    tool_executor: ToolExecutor
    checkpointer: Any | None = None

    async def __call__(
        self,
        *,
        spec: AgentSpec,
        run_id: str,
        ticket_id: str,
        task: str,
        verified_evidence: list[dict[str, Any]],
        session_id: str,
        context: dict[str, Any] | None = None,
        handoff_packet: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        upstream_evidence = list(verified_evidence)
        if not upstream_evidence and context:
            upstream_evidence = _evidence_from_typed_context(context)

        initial_tools = (
            frozenset({"get_ticket"})
            if "get_ticket" in spec.allowed_tools
            else spec.allowed_tools
        )
        state = initial_agent_state(
            spec,
            run_id,
            ticket_id,
            verified_evidence=upstream_evidence,
            allowed_tools=initial_tools,
        )
        task_payload = {
            "task": task,
            "context": context or {},
            "handoff_packet": handoff_packet,
        }
        state["messages"].append(
            {
                "role": "user",
                "content": (
                    "这是本角色的结构化任务输入；不要尝试读取其他 Agent 会话：\n"
                    + json.dumps(task_payload, ensure_ascii=False, default=str)
                ),
            }
        )
        builder = build_agent_subgraph(
            spec,
            chat_fn=self.chat_fn,
            tool_executor=self.tool_executor,
            capability_updater=_scoped_capability_updater(spec),
        )
        graph = (
            builder.compile(checkpointer=self.checkpointer)
            if self.checkpointer is not None
            else builder.compile()
        )
        config = {"configurable": {"thread_id": session_id}}
        result = await graph.ainvoke(
            state,
            config=config,
        )
        if result.get("__interrupt__"):
            nested_interrupt = result["__interrupt__"][0]
            resume = interrupt(nested_interrupt.value)
            result = await graph.ainvoke(Command(resume=resume), config=config)
        return result


def _scoped_capability_updater(spec: AgentSpec):
    def update(
        state: dict[str, Any],
        observation: dict[str, Any],
    ) -> Mapping[str, Any] | None:
        if observation.get("succeeded") is not True:
            return None
        payload = _decode(str(observation.get("content", "")))
        if observation.get("tool") == "get_ticket" and isinstance(payload, dict):
            if str(payload.get("id")) != str(state.get("ticket_id")):
                return None
            customer_id = str(payload.get("customer_id") or "").strip() or None
            allowed = set(spec.allowed_tools)
            if not customer_id:
                allowed.difference_update(CUSTOMER_TOOLS)
            allowed.discard("draft_refund_request")
            return {"customer_id": customer_id, "allowed_tools": sorted(allowed)}
        if observation.get("tool") == "list_customer_orders" and isinstance(payload, list):
            customer_id = state.get("customer_id")
            order_ids = sorted(
                {
                    str(item["id"])
                    for item in payload
                    if isinstance(item, dict)
                    and item.get("id")
                    and (not customer_id or item.get("customer_id") == customer_id)
                }
            )
            allowed = set(state.get("allowed_tools", []))
            if order_ids and "draft_refund_request" in spec.allowed_tools:
                allowed.add("draft_refund_request")
            return {"allowed_order_ids": order_ids, "allowed_tools": sorted(allowed)}
        return None

    return update


def _evidence_from_typed_context(context: dict[str, Any]) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            for evidence_id in value.get("evidence_ids", []):
                if not any(item["id"] == str(evidence_id) for item in evidence):
                    evidence.append({"id": str(evidence_id), "type": "typed_position"})
            for child in value.values():
                if isinstance(child, (dict, list)):
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(context)
    return evidence


def _decode(content: str) -> Any:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and set(payload) == {"result"}:
        return payload["result"]
    return payload
