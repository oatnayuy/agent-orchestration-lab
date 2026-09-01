"""高风险退款争议：三种独立立场、Judge 裁决和回复 Agent。"""
from __future__ import annotations

from operator import add
from typing import Annotated, Any, Awaitable, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from agents.state import trace_entry
from runtime.agent_spec import AgentSpec
from runtime.skills import load_skill_bundle
from runtime.telemetry import merge_metrics

RoleRunner = Callable[..., Awaitable[dict[str, Any]]]


class DebateState(TypedDict, total=False):
    run_id: str
    mode: str
    scenario: str
    ticket_id: str
    request: str
    evidence: list[dict[str, Any]]
    positions: dict[str, dict[str, Any]]
    verdict: dict[str, Any]
    judge_issues: list[dict[str, str]]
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
        system_prompt=f"{instruction}\n\nSkill：\n\n{bundle.prompt}",
        skill_names=(skill_name,),
        allowed_tools=tools,
        denied_tools=frozenset(
            {"append_internal_note", "draft_refund_request", "mark_ticket_escalated"}
        ),
        temperature=0.0,
    )


POSITION_SPECS = (
    (
        "customer",
        _spec(
            "customer_advocate",
            "客户权益代表",
            "从客户影响角度形成结构化立场，不读取其他 Agent 会话。",
            "customer-advocacy",
            frozenset({"get_ticket", "get_customer", "list_customer_orders"}),
        ),
    ),
    (
        "policy",
        _spec(
            "policy_agent",
            "退款政策代表",
            "从政策一致性和权限边界形成结构化立场。",
            "policy-risk",
            frozenset({"get_ticket", "list_customer_orders", "search_similar_tickets"}),
        ),
    ),
    (
        "risk",
        _spec(
            "risk_agent",
            "账号风险代表",
            "从欺诈和误伤风险形成结构化立场。",
            "risk-review",
            frozenset({"get_ticket", "get_customer", "search_similar_tickets"}),
        ),
    ),
)
EVIDENCE_SPEC = _spec(
    "evidence_agent",
    "争议证据核验",
    "在辩论开始前核验目标工单、客户和订单，建立唯一的共同证据快照。",
    "evidence-verification",
    frozenset({"get_ticket", "get_customer", "list_customer_orders"}),
)
JUDGE_SPEC = _spec(
    "judge_agent",
    "争议裁决者",
    "只读取三份结构化 positions，逐项处理 material_conflicts，不调用业务工具。",
    "risk-review",
    frozenset(),
)
WRITER_SPEC = _spec(
    "response_writer",
    "裁决回复起草",
    "根据 Judge 裁决生成客户回复，保留人工审批边界。",
    "support-reply-style",
    frozenset(),
)


def validate_judge_verdict(
    positions: dict[str, dict[str, Any]],
    verdict: dict[str, Any],
) -> list[dict[str, str]]:
    required = {
        str(conflict)
        for position in positions.values()
        for conflict in position.get("material_conflicts", [])
    }
    addressed = {str(item) for item in verdict.get("addressed_conflicts", [])}
    missing = sorted(required - addressed)
    if not missing:
        return []
    return [
        {
            "code": "unaddressed_conflicts",
            "message": f"Judge 未处理重大冲突: {missing}",
            "path": "verdict.addressed_conflicts",
        }
    ]


def build_debate_graph(*, role_runner: RoleRunner, checkpointer: Any | None = None):
    async def evidence_node(state: DebateState) -> dict[str, Any]:
        response = await role_runner(
            spec=EVIDENCE_SPEC,
            run_id=state["run_id"],
            ticket_id=state["ticket_id"],
            task="核验辩论所需的工单、客户和订单，形成共同证据快照",
            verified_evidence=list(state.get("evidence", [])),
            context={"request": state.get("request", "")},
            session_id=f"{state['run_id']}:{EVIDENCE_SPEC.name}:evidence",
        )
        result = dict(response.get("result") or {})
        evidence = list(response.get("evidence") or result.get("evidence") or [])
        return {
            "evidence": evidence,
            "metrics": merge_metrics(state.get("metrics"), response.get("metrics")),
            "trace": [trace_entry(EVIDENCE_SPEC.name, "建立共同证据")],
        }

    def position_node(key: str, spec: AgentSpec):
        async def run(state: DebateState) -> dict[str, Any]:
            response = await role_runner(
                spec=spec,
                run_id=state["run_id"],
                ticket_id=state["ticket_id"],
                task="基于共同证据输出结构化 position",
                verified_evidence=list(state.get("evidence", [])),
                context={"request": state.get("request", ""), "position_key": key},
                session_id=f"{state['run_id']}:{spec.name}:position",
            )
            result = dict(response.get("result") or {})
            positions = dict(state.get("positions", {}))
            positions[key] = dict(result.get("position") or {})
            return {
                "positions": positions,
                "metrics": merge_metrics(state.get("metrics"), response.get("metrics")),
                "trace": [trace_entry(spec.name, "提交立场", key)],
            }

        return run

    async def judge_node(state: DebateState) -> dict[str, Any]:
        response = await role_runner(
            spec=JUDGE_SPEC,
            run_id=state["run_id"],
            ticket_id=state["ticket_id"],
            task="裁决所有结构化立场和重大冲突",
            verified_evidence=[],
            context={
                "request": state.get("request", ""),
                "positions": dict(state.get("positions", {})),
            },
            session_id=f"{state['run_id']}:{JUDGE_SPEC.name}:judge",
        )
        result = dict(response.get("result") or {})
        verdict = dict(result.get("verdict") or {})
        return {
            "verdict": verdict,
            "judge_issues": validate_judge_verdict(state.get("positions", {}), verdict),
            "metrics": merge_metrics(state.get("metrics"), response.get("metrics")),
            "trace": [trace_entry(JUDGE_SPEC.name, "裁决")],
        }

    async def writer_node(state: DebateState) -> dict[str, Any]:
        response = await role_runner(
            spec=WRITER_SPEC,
            run_id=state["run_id"],
            ticket_id=state["ticket_id"],
            task="根据裁决生成客户回复",
            verified_evidence=list(state.get("evidence", [])),
            context={
                "request": state.get("request", ""),
                "positions": dict(state.get("positions", {})),
                "verdict": dict(state.get("verdict", {})),
                "judge_issues": list(state.get("judge_issues", [])),
            },
            session_id=f"{state['run_id']}:{WRITER_SPEC.name}:writer",
        )
        return {
            "result": dict(response.get("result") or {}),
            "metrics": merge_metrics(state.get("metrics"), response.get("metrics")),
            "trace": [trace_entry(WRITER_SPEC.name, "起草回复")],
        }

    graph = StateGraph(DebateState)
    graph.add_node("evidence", evidence_node)
    previous = None
    for key, spec in POSITION_SPECS:
        node_name = f"position_{key}"
        graph.add_node(node_name, position_node(key, spec))
        if previous is None:
            graph.add_edge("evidence", node_name)
        else:
            graph.add_edge(previous, node_name)
        previous = node_name
    graph.add_edge(START, "evidence")
    graph.add_node("judge", judge_node)
    graph.add_node("writer", writer_node)
    assert previous is not None
    graph.add_edge(previous, "judge")
    graph.add_edge("judge", "writer")
    graph.add_edge("writer", END)
    return graph.compile(checkpointer=checkpointer)
