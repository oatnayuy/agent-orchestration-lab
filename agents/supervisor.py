"""跨领域工单：LLM Supervisor 动态委派安全与账务专家。"""
from __future__ import annotations

from operator import add
from typing import Annotated, Any, Awaitable, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from agents.state import trace_entry
from runtime.agent_spec import AgentSpec
from runtime.skills import load_skill_bundle
from runtime.telemetry import merge_metrics

RoleRunner = Callable[..., Awaitable[dict[str, Any]]]
SPECIALIST_NAMES = frozenset({"security_specialist", "billing_specialist"})


class SupervisorState(TypedDict, total=False):
    run_id: str
    mode: str
    scenario: str
    ticket_id: str
    request: str
    evidence: list[dict[str, Any]]
    completed_agents: list[str]
    agent_results: dict[str, dict[str, Any]]
    delegation_count: int
    route: dict[str, Any]
    result: dict[str, Any] | None
    review: dict[str, Any] | None
    metrics: dict[str, Any]
    trace: Annotated[list[dict[str, str]], add]


def _spec(
    name: str,
    description: str,
    instruction: str,
    skills: tuple[str, ...],
    tools: frozenset[str],
) -> AgentSpec:
    bundle = load_skill_bundle(list(skills))
    return AgentSpec(
        name=name,
        description=description,
        system_prompt=f"{instruction}\n\nSkills：\n\n{bundle.prompt}",
        skill_names=skills,
        allowed_tools=tools,
        denied_tools=frozenset(
            {"append_internal_note", "draft_refund_request", "mark_ticket_escalated"}
        ),
        temperature=0.0,
    )


SUPERVISOR_SPEC = _spec(
    "supervisor_agent",
    "跨域任务调度",
    "根据已完成任务输出 route.next_agent、reason、task；不要直接处理业务。",
    ("cross-domain-supervisor",),
    frozenset({"get_ticket"}),
)
SECURITY_SPEC = _spec(
    "security_specialist",
    "账号安全专家",
    "调查未知登录和账号盗用风险，只输出证据化结论。",
    ("security-escalation",),
    frozenset({"get_ticket", "get_customer", "search_similar_tickets"}),
)
BILLING_SPEC = _spec(
    "billing_specialist",
    "账务专家",
    "调查异常账单、订单和订阅，只提出需要审批的建议。",
    ("refund-policy",),
    frozenset(
        {"get_ticket", "get_customer", "list_customer_orders", "get_subscription"}
    ),
)
SYNTHESIS_SPEC = _spec(
    "synthesis_agent",
    "跨域结论合成",
    "合并安全与账务专家的结构化结果，生成一份客户回复。",
    ("support-reply-style",),
    frozenset(),
)
REVIEWER_SPEC = _spec(
    "reviewer_agent",
    "跨域回复质检",
    "检查是否覆盖安全与账务结论并保留审批边界。",
    ("support-reply-style",),
    frozenset(),
)


def guard_supervisor_route(
    route: dict[str, Any],
    *,
    completed_agents: frozenset[str],
    delegation_count: int,
    max_delegations: int,
) -> dict[str, Any]:
    guarded = dict(route)
    target = str(guarded.get("next_agent", ""))
    if delegation_count >= max_delegations:
        return {**guarded, "next_agent": "synthesis", "guard_reason": "达到委派上限"}
    if target not in SPECIALIST_NAMES | {"synthesis"}:
        return {**guarded, "next_agent": "synthesis", "guard_reason": f"目标 {target} 不可用"}
    if target in completed_agents:
        return {**guarded, "next_agent": "synthesis", "guard_reason": f"目标 {target} 已完成"}
    return guarded


def build_supervisor_graph(
    *,
    role_runner: RoleRunner,
    max_delegations: int = 4,
    checkpointer: Any | None = None,
):
    async def call_role(
        state: SupervisorState,
        spec: AgentSpec,
        task: str,
        suffix: str,
    ) -> dict[str, Any]:
        response = await role_runner(
            spec=spec,
            run_id=state["run_id"],
            ticket_id=state["ticket_id"],
            task=task,
            verified_evidence=list(state.get("evidence", [])),
            context={
                "request": state.get("request", ""),
                "completed_agents": list(state.get("completed_agents", [])),
                "agent_results": dict(state.get("agent_results", {})),
                "route": state.get("route"),
            },
            session_id=(
                f"{state['run_id']}:{spec.name}:{suffix}:"
                f"{int(state.get('delegation_count', 0))}"
            ),
        )
        result = dict(response.get("result") or {})
        evidence = list(
            response.get("evidence") or result.get("evidence") or state.get("evidence", [])
        )
        agent_results = dict(state.get("agent_results", {}))
        agent_results[f"{spec.name}:{int(state.get('delegation_count', 0))}"] = result
        return {
            "result": result,
            "evidence": evidence,
            "agent_results": agent_results,
            "metrics": merge_metrics(state.get("metrics"), response.get("metrics")),
        }

    async def supervisor_node(state: SupervisorState) -> dict[str, Any]:
        output = await call_role(state, SUPERVISOR_SPEC, "选择下一位专家或开始合成", "route")
        raw_route = output["result"].get("route") or {
            "next_agent": "synthesis",
            "reason": "缺少结构化路由",
            "task": "合成已有结论",
        }
        route = guard_supervisor_route(
            raw_route,
            completed_agents=frozenset(state.get("completed_agents", [])),
            delegation_count=int(state.get("delegation_count", 0)),
            max_delegations=max_delegations,
        )
        return {
            "route": route,
            "evidence": output["evidence"],
            "agent_results": output["agent_results"],
            "metrics": output["metrics"],
            "trace": [trace_entry(SUPERVISOR_SPEC.name, "路由", route["next_agent"])],
        }

    def specialist_node(spec: AgentSpec):
        async def run(state: SupervisorState) -> dict[str, Any]:
            task = str((state.get("route") or {}).get("task") or spec.description)
            output = await call_role(state, spec, task, "specialist")
            completed = [*state.get("completed_agents", []), spec.name]
            return {
                "evidence": output["evidence"],
                "completed_agents": completed,
                "agent_results": output["agent_results"],
                "metrics": output["metrics"],
                "delegation_count": int(state.get("delegation_count", 0)) + 1,
                "trace": [trace_entry(spec.name, "完成专家任务")],
            }

        return run

    async def synthesis_node(state: SupervisorState) -> dict[str, Any]:
        output = await call_role(state, SYNTHESIS_SPEC, "合并所有专家结论", "synthesis")
        return {
            "result": output["result"],
            "agent_results": output["agent_results"],
            "metrics": output["metrics"],
            "trace": [trace_entry(SYNTHESIS_SPEC.name, "合成")],
        }

    async def reviewer_node(state: SupervisorState) -> dict[str, Any]:
        output = await call_role(state, REVIEWER_SPEC, "质检跨域回复", "review")
        review = output["result"].get("review") or {
            "approved": False,
            "issues": ["缺少质检结论"],
        }
        return {
            "review": review,
            "agent_results": output["agent_results"],
            "metrics": output["metrics"],
            "trace": [trace_entry(REVIEWER_SPEC.name, "质检")],
        }

    graph = StateGraph(SupervisorState)
    graph.add_node("supervisor", supervisor_node)
    graph.add_node("security_specialist", specialist_node(SECURITY_SPEC))
    graph.add_node("billing_specialist", specialist_node(BILLING_SPEC))
    graph.add_node("synthesis", synthesis_node)
    graph.add_node("reviewer", reviewer_node)
    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        lambda state: state.get("route", {}).get("next_agent", "synthesis"),
        {
            "security_specialist": "security_specialist",
            "billing_specialist": "billing_specialist",
            "synthesis": "synthesis",
        },
    )
    graph.add_edge("security_specialist", "supervisor")
    graph.add_edge("billing_specialist", "supervisor")
    graph.add_edge("synthesis", "reviewer")
    graph.add_edge("reviewer", END)
    return graph.compile(checkpointer=checkpointer)
