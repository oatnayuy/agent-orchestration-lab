"""技术、账务与挽留专家通过结构化 HandoffPacket 自主交接。"""
from __future__ import annotations

from operator import add
from typing import Annotated, Any, Awaitable, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from agents.state import trace_entry
from domain.models import HandoffPacket
from runtime.agent_spec import AgentSpec
from runtime.skills import load_skill_bundle
from runtime.telemetry import merge_metrics

RoleRunner = Callable[..., Awaitable[dict[str, Any]]]
ALLOWED_HANDOFFS = {
    "technical_specialist": frozenset({"billing_specialist", "retention_specialist"}),
    "billing_specialist": frozenset({"technical_specialist", "retention_specialist"}),
    "retention_specialist": frozenset(),
}


class InvalidHandoffError(ValueError):
    """Agent 请求了不在拓扑白名单中的交接。"""


class HandoffState(TypedDict, total=False):
    run_id: str
    mode: str
    scenario: str
    ticket_id: str
    request: str
    active_agent: str
    evidence: list[dict[str, Any]]
    handoff_packet: dict[str, Any] | None
    handoff_count: int
    visited_edges: list[str]
    result: dict[str, Any] | None
    metrics: dict[str, Any]
    trace: Annotated[list[dict[str, str]], add]


def _spec(
    name: str,
    description: str,
    instruction: str,
    skill_name: str,
    tools: frozenset[str],
) -> AgentSpec:
    bundle = load_skill_bundle([skill_name])
    return AgentSpec(
        name=name,
        description=description,
        system_prompt=(
            f"{instruction}\n需要其他领域时输出 status=handoff 和 handoff.to_agent、facts、"
            f"evidence、unresolved_work、reason。\n\nSkill：\n\n{bundle.prompt}"
        ),
        skill_names=(skill_name,),
        allowed_tools=tools,
        denied_tools=frozenset(
            {"append_internal_note", "draft_refund_request", "mark_ticket_escalated"}
        ),
        temperature=0.0,
    )


SPECS = {
    "technical_specialist": _spec(
        "technical_specialist",
        "技术支持专家",
        "调查套餐升级后功能未生效问题。",
        "technical-support",
        frozenset({"get_ticket", "get_customer", "get_subscription", "search_similar_tickets"}),
    ),
    "billing_specialist": _spec(
        "billing_specialist",
        "账务专家",
        "核验升级订单、扣费和退款资格，不执行写操作。",
        "refund-policy",
        frozenset({"get_ticket", "get_customer", "list_customer_orders"}),
    ),
    "retention_specialist": _spec(
        "retention_specialist",
        "订阅挽留专家",
        "在技术和账务事实明确后处理取消续费诉求。",
        "retention",
        frozenset({"get_ticket", "get_customer", "get_subscription"}),
    ),
}


def validate_handoff_target(current_agent: str, target_agent: str) -> None:
    if target_agent not in ALLOWED_HANDOFFS.get(current_agent, frozenset()):
        raise InvalidHandoffError(f"不允许交接: {current_agent} -> {target_agent}")


def build_handoff_graph(
    *,
    role_runner: RoleRunner,
    max_handoffs: int = 3,
    checkpointer: Any | None = None,
):
    async def specialist_node(state: HandoffState) -> dict[str, Any]:
        current = state.get("active_agent", "technical_specialist")
        if current not in SPECS:
            raise InvalidHandoffError(f"未知专家: {current}")
        spec = SPECS[current]
        response = await role_runner(
            spec=spec,
            run_id=state["run_id"],
            ticket_id=state["ticket_id"],
            task="处理当前领域问题，必要时发起结构化交接",
            verified_evidence=list(state.get("evidence", [])),
            context={"request": state.get("request", "")},
            handoff_packet=state.get("handoff_packet"),
            session_id=f"{state['run_id']}:{current}:handoff:{int(state.get('handoff_count', 0))}",
        )
        result = dict(response.get("result") or {})
        evidence = list(
            response.get("evidence") or result.get("evidence") or state.get("evidence", [])
        )
        metrics = merge_metrics(state.get("metrics"), response.get("metrics"))
        if result.get("status") != "handoff":
            return {
                "result": result,
                "evidence": evidence,
                "metrics": metrics,
                "trace": [trace_entry(current, "完成")],
            }

        if int(state.get("handoff_count", 0)) >= max_handoffs:
            return {
                "result": {
                    **result,
                    "status": "stopped",
                    "internal_note": "达到 Handoff 上限，停止继续交接。",
                },
                "metrics": metrics,
                "trace": [trace_entry(current, "停止", "达到 Handoff 上限")],
            }
        raw = result.get("handoff") or {}
        target = str(raw.get("to_agent", ""))
        validate_handoff_target(current, target)
        edge = f"{current}->{target}"
        if edge in state.get("visited_edges", []):
            raise InvalidHandoffError(f"检测到重复交接边: {edge}")

        packet = HandoffPacket(
            from_agent=current,
            to_agent=target,
            ticket_id=state["ticket_id"],
            facts=tuple(raw.get("facts") or ()),
            evidence=tuple(raw.get("evidence") or evidence),
            unresolved_work=tuple(str(item) for item in raw.get("unresolved_work") or ()),
            reason=str(raw.get("reason") or "需要下一领域专家"),
        )
        return {
            "active_agent": target,
            "handoff_packet": packet.to_dict(),
            "handoff_count": int(state.get("handoff_count", 0)) + 1,
            "visited_edges": [*state.get("visited_edges", []), edge],
            "evidence": evidence,
            "metrics": metrics,
            "trace": [trace_entry(current, "交接", target)],
        }

    graph = StateGraph(HandoffState)
    graph.add_node("specialist", specialist_node)
    graph.add_edge(START, "specialist")
    graph.add_conditional_edges(
        "specialist",
        lambda state: "done" if state.get("result") is not None else "continue",
        {"continue": "specialist", "done": END},
    )
    return graph.compile(checkpointer=checkpointer)
