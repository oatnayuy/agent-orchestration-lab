"""带确定性闸门的动态 Supervisor 图。"""
from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from agents.pipeline import (
    draft_node,
    load_context_node,
    load_skills_node,
    review_node,
    revise_node,
    triage_node,
)
from agents.state import NodeFn, SupportState, trace_entry

ROUTE_LABELS = {
    "context": "上下文",
    "triage": "分诊",
    "skills": "技能",
    "writer": "撰写",
    "reviewer": "质检",
    "done": "完成",
}


def required_next_step(state: SupportState, max_revisions: int = 2) -> dict[str, Any]:
    if not state.get("ticket"):
        return {"next_agent": "context", "reason": "缺少工单上下文", "confidence": 1.0}
    if not state.get("category"):
        return {"next_agent": "triage", "reason": "缺少分诊分类", "confidence": 1.0}
    if not state.get("skill_names"):
        return {"next_agent": "skills", "reason": "缺少政策 Skill", "confidence": 1.0}
    if not state.get("result"):
        return {"next_agent": "writer", "reason": "缺少处理草稿", "confidence": 1.0}
    review = state.get("review")
    if review and review.get("approved"):
        return {"next_agent": "done", "reason": "质检已通过", "confidence": 1.0}
    if review and not review.get("approved"):
        if state.get("revision_count", 0) >= max_revisions:
            return {"next_agent": "done", "reason": "修订预算已耗尽", "confidence": 1.0}
        return {"next_agent": "writer", "reason": "质检未通过，需要修订", "confidence": 1.0}
    return {"next_agent": "reviewer", "reason": "已有草稿，待质检", "confidence": 1.0}


def guard_supervisor_decision(
    state: SupportState,
    decision: dict[str, Any],
    *,
    max_revisions: int = 2,
) -> dict[str, Any]:
    required = required_next_step(state, max_revisions=max_revisions)
    if decision.get("next_agent") == required["next_agent"]:
        return {
            "next_agent": decision["next_agent"],
            "reason": decision.get("reason", ""),
            "confidence": float(decision.get("confidence", 0.5)),
        }
    return {
        "next_agent": required["next_agent"],
        "reason": f"闸门覆盖：{required['reason']}",
        "confidence": 1.0,
    }


def supervisor_node(state: SupportState, max_revisions: int = 2) -> dict[str, Any]:
    guarded = guard_supervisor_decision(state, required_next_step(state, max_revisions), max_revisions=max_revisions)
    return {
        "route": guarded,
        "trace": [trace_entry("调度器", _route_label(guarded["next_agent"]), guarded["reason"])],
    }


def writer_or_reviser_node(state: SupportState) -> dict[str, Any]:
    if state.get("review") and not (state.get("review") or {}).get("approved"):
        return revise_node(state)
    return draft_node(state)


def build_supervisor_graph(
    *,
    supervisor: NodeFn | None = None,
    context: NodeFn = load_context_node,
    triage: NodeFn = triage_node,
    skills: NodeFn = load_skills_node,
    writer: NodeFn = writer_or_reviser_node,
    reviewer: NodeFn = review_node,
    max_revisions: int = 2,
):
    if supervisor is None:
        supervisor = lambda state: supervisor_node(state, max_revisions=max_revisions)

    graph = StateGraph(SupportState)
    graph.add_node("supervisor", supervisor)
    graph.add_node("context", context)
    graph.add_node("triage", triage)
    graph.add_node("skills", skills)
    graph.add_node("writer", writer)
    graph.add_node("reviewer", reviewer)
    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        lambda state: (state.get("route") or {}).get("next_agent", "done"),
        {
            "context": "context",
            "triage": "triage",
            "skills": "skills",
            "writer": "writer",
            "reviewer": "reviewer",
            "done": END,
        },
    )
    for node in ("context", "triage", "skills", "writer", "reviewer"):
        graph.add_edge(node, "supervisor")
    return graph.compile()


def _route_label(route: str) -> str:
    return ROUTE_LABELS.get(route, route)
