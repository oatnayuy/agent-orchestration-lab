"""使用共享 Runtime 的单 Agent 动态 Skill 基线。"""
from __future__ import annotations

import json
from typing import Any, Mapping

from langgraph.graph import StateGraph

from agents.state import AgentSessionState
from runtime.agent_runtime import ChatFn, ToolExecutor, build_agent_subgraph, initial_agent_state
from runtime.agent_spec import AgentSpec, ResourceScope, resolve_tools
from runtime.skills import load_skill_bundle, select_skill_names
from runtime.tool_policy import READ_TOOLS, WRITE_TOOLS

GENERALIST_TOOLS = READ_TOOLS | WRITE_TOOLS
BASE_PROMPT = """你是单 Agent 客服运营助手。
先查询目标工单，再按已验证的工单类别加载 Skills 并使用当前提供的工具。
不得读取其他客户或订单，不得声称写操作已经完成。
最终只输出 JSON 对象，并引用成功工具观察中的证据 ID。"""

GENERALIST_SPEC = AgentSpec(
    name="single_agent",
    description="覆盖四类客服场景的通用单 Agent 基线",
    system_prompt=BASE_PROMPT,
    allowed_tools=GENERALIST_TOOLS,
    max_steps=8,
    temperature=0.0,
)


def initial_single_agent_state(
    run_id: str,
    ticket_id: str,
    request: str = "",
) -> AgentSessionState:
    return initial_agent_state(
        GENERALIST_SPEC,
        run_id,
        ticket_id,
        request=request,
        allowed_tools=frozenset({"get_ticket"}),
    )


def build_single_agent_graph(
    *,
    chat_fn: ChatFn,
    tool_executor: ToolExecutor,
) -> StateGraph:
    return build_agent_subgraph(
        GENERALIST_SPEC,
        chat_fn=chat_fn,
        tool_executor=tool_executor,
        capability_updater=_update_capabilities,
    )


def _update_capabilities(
    state: dict[str, Any],
    observation: dict[str, Any],
) -> Mapping[str, Any] | None:
    if observation.get("succeeded") is not True:
        return None
    tool_name = observation.get("tool")
    payload = _decode(str(observation.get("content", "")))
    if tool_name == "get_ticket" and isinstance(payload, dict):
        if str(payload.get("id")) != str(state.get("ticket_id")):
            return None
        customer_id = str(payload.get("customer_id") or "").strip() or None
        category = str(payload.get("category") or "general")
        risk_level = "high" if "security" in category or "risk" in category else "medium"
        bundle = load_skill_bundle(select_skill_names(category, risk_level))
        scope = ResourceScope(
            ticket_id=str(state["ticket_id"]),
            customer_id=customer_id,
            allowed_order_ids=frozenset(),
            allowed_tools=GENERALIST_TOOLS,
        )
        resolved = resolve_tools(GENERALIST_SPEC, bundle, GENERALIST_TOOLS, scope)
        resolved = resolved - {"draft_refund_request"}
        return {
            "customer_id": customer_id,
            "allowed_tools": sorted(resolved),
            "skill_names": bundle.names,
            "system_prompt": f"{BASE_PROMPT}\n\n本轮激活的 Skills：\n\n{bundle.prompt}",
        }
    if tool_name == "list_customer_orders" and isinstance(payload, list):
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
        allowed_tools = set(state.get("allowed_tools", []))
        if order_ids and "refund-policy" in state.get("skill_names", []):
            allowed_tools.add("draft_refund_request")
        return {
            "allowed_order_ids": order_ids,
            "allowed_tools": sorted(allowed_tools),
        }
    return None


def _decode(content: str) -> Any:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and set(payload) == {"result"}:
        return payload["result"]
    return payload
