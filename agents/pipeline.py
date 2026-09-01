"""标准退款场景：固定 evidence → policy → writer → reviewer 多 Agent SOP。"""
from __future__ import annotations

from operator import add
from typing import Annotated, Any, Awaitable, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from agents.state import trace_entry
from runtime.agent_spec import AgentSpec
from runtime.skills import load_skill_bundle
from runtime.telemetry import merge_metrics

RoleRunner = Callable[..., Awaitable[dict[str, Any]]]


class PipelineState(TypedDict, total=False):
    run_id: str
    mode: str
    scenario: str
    ticket_id: str
    request: str
    evidence: list[dict[str, Any]]
    agent_results: dict[str, dict[str, Any]]
    result: dict[str, Any] | None
    review: dict[str, Any] | None
    revision_count: int
    metrics: dict[str, Any]
    trace: Annotated[list[dict[str, str]], add]


def _spec(
    name: str,
    description: str,
    instruction: str,
    skill_names: tuple[str, ...],
    tools: frozenset[str],
) -> AgentSpec:
    bundle = load_skill_bundle(list(skill_names))
    return AgentSpec(
        name=name,
        description=description,
        system_prompt=f"{instruction}\n\n必须遵守以下 Skills：\n\n{bundle.prompt}",
        skill_names=skill_names,
        allowed_tools=tools,
        denied_tools=frozenset(
            {"append_internal_note", "draft_refund_request", "mark_ticket_escalated"}
        ),
        temperature=0.0,
    )


EVIDENCE_SPEC = _spec(
    "evidence_agent",
    "退款事实核验",
    "读取目标工单、客户和订单，输出已验证证据及缺口。",
    ("evidence-verification",),
    frozenset({"get_ticket", "get_customer", "list_customer_orders"}),
)
POLICY_SPEC = _spec(
    "policy_agent",
    "退款政策判断",
    "只依据上游证据判断是否可建议退款草稿以及审批要求。",
    ("refund-review",),
    frozenset(),
)
WRITER_SPEC = _spec(
    "writer_agent",
    "客服回复起草",
    "将事实和政策结论写成客户回复与内部备注，不执行写操作。",
    ("support-reply-style",),
    frozenset(),
)
REVIEWER_SPEC = _spec(
    "reviewer_agent",
    "回复质检",
    "检查证据引用、退款承诺和审批边界，返回 review.approved 与 issues。",
    ("refund-review", "support-reply-style"),
    frozenset(),
)


def build_pipeline_graph(
    *,
    role_runner: RoleRunner,
    max_revisions: int = 2,
    checkpointer: Any | None = None,
):
    if max_revisions < 0:
        raise ValueError("max_revisions 不能小于 0")

    async def invoke_role(
        state: PipelineState,
        spec: AgentSpec,
        task: str,
        phase: str,
    ) -> dict[str, Any]:
        revision = int(state.get("revision_count", 0))
        response = await role_runner(
            spec=spec,
            run_id=state["run_id"],
            ticket_id=state["ticket_id"],
            task=task,
            verified_evidence=list(state.get("evidence", [])),
            context={
                "request": state.get("request", ""),
                "agent_results": dict(state.get("agent_results", {})),
                "review": state.get("review"),
                "revision_count": revision,
            },
            session_id=f"{state['run_id']}:{spec.name}:{phase}:{revision}",
        )
        result = dict(response.get("result") or {})
        evidence = list(
            response.get("evidence")
            or result.get("evidence")
            or state.get("evidence", [])
        )
        agent_results = dict(state.get("agent_results", {}))
        agent_results[f"{spec.name}:{phase}:{revision}"] = result
        return {
            "result": result,
            "evidence": evidence,
            "agent_results": agent_results,
            "metrics": merge_metrics(state.get("metrics"), response.get("metrics")),
        }

    async def evidence_node(state: PipelineState) -> dict[str, Any]:
        output = await invoke_role(state, EVIDENCE_SPEC, "核验退款工单和关联订单", "evidence")
        return {
            "evidence": output["evidence"],
            "agent_results": output["agent_results"],
            "metrics": output["metrics"],
            "trace": [trace_entry(EVIDENCE_SPEC.name, "核验证据")],
        }

    async def policy_node(state: PipelineState) -> dict[str, Any]:
        output = await invoke_role(state, POLICY_SPEC, "根据已验证证据判断退款政策", "policy")
        return {
            "agent_results": output["agent_results"],
            "metrics": output["metrics"],
            "trace": [trace_entry(POLICY_SPEC.name, "判断政策")],
        }

    async def writer_node(state: PipelineState) -> dict[str, Any]:
        phase = "revision" if state.get("review") else "draft"
        task = "根据质检问题修订回复" if phase == "revision" else "起草客户回复和内部备注"
        output = await invoke_role(state, WRITER_SPEC, task, phase)
        patch: dict[str, Any] = {
            "result": output["result"],
            "agent_results": output["agent_results"],
            "metrics": output["metrics"],
            "trace": [trace_entry(WRITER_SPEC.name, task)],
        }
        if phase == "revision":
            patch["revision_count"] = int(state.get("revision_count", 0)) + 1
        return patch

    async def reviewer_node(state: PipelineState) -> dict[str, Any]:
        output = await invoke_role(state, REVIEWER_SPEC, "质检当前回复", "review")
        review = output["result"].get("review") or {
            "approved": False,
            "issues": ["缺少结构化质检结论"],
        }
        return {
            "review": review,
            "agent_results": output["agent_results"],
            "metrics": output["metrics"],
            "trace": [trace_entry(REVIEWER_SPEC.name, "质检", str(review.get("approved")))],
        }

    graph = StateGraph(PipelineState)
    graph.add_node("evidence", evidence_node)
    graph.add_node("policy", policy_node)
    graph.add_node("writer", writer_node)
    graph.add_node("reviewer", reviewer_node)
    graph.add_edge(START, "evidence")
    graph.add_edge("evidence", "policy")
    graph.add_edge("policy", "writer")
    graph.add_edge("writer", "reviewer")
    graph.add_conditional_edges(
        "reviewer",
        lambda state: "done"
        if (state.get("review") or {}).get("approved")
        or int(state.get("revision_count", 0)) >= max_revisions
        else "revise",
        {"revise": "writer", "done": END},
    )
    return graph.compile(checkpointer=checkpointer)
