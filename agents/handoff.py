"""客服 specialist 交接图。"""
from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from agents.pipeline import draft_node, load_context_node, review_node, triage_node
from agents.state import SupportState, trace_entry
from runtime.skills import load_skill_bundle, select_skill_names

AGENT_LABELS = {
    "triage": "分诊",
    "billing_specialist": "账务专家",
    "technical_specialist": "技术专家",
    "security_specialist": "安全专家",
    "retention_specialist": "留存专家",
    "reply_writer": "回复撰写",
    "reviewer": "质检",
}

CATEGORY_LABELS = {
    "billing": "账务",
    "technical": "技术",
    "security": "安全",
    "retention": "留存",
    "general": "通用",
}

ALLOWED_HANDOFFS: dict[str, set[str]] = {
    "triage": {"billing_specialist", "technical_specialist", "security_specialist", "retention_specialist"},
    "billing_specialist": {"reply_writer"},
    "technical_specialist": {"reply_writer"},
    "security_specialist": {"reply_writer"},
    "retention_specialist": {"reply_writer"},
    "reply_writer": {"reviewer"},
    "reviewer": set(),
}


def validate_handoff_target(current_agent: str, target_agent: str) -> None:
    allowed = ALLOWED_HANDOFFS.get(current_agent, set())
    if target_agent not in allowed:
        raise ValueError(f"{current_agent} 不能交接给 {target_agent}；允许目标：{sorted(allowed)}")


def handoff_command(
    *,
    current_agent: str,
    target_agent: str,
    update: dict[str, Any] | None = None,
    reason: str = "",
) -> Command:
    validate_handoff_target(current_agent, target_agent)
    patch = dict(update or {})
    patch["trace"] = [
        *list(patch.get("trace") or []),
        trace_entry(_agent_label(current_agent), f"交接->{_agent_label(target_agent)}", reason),
    ]
    return Command(update=patch, goto=target_agent)


def triage_handoff_node(state: SupportState) -> Command:
    patch = triage_node(state)
    category = patch.get("category", "general")
    target = {
        "billing": "billing_specialist",
        "technical": "technical_specialist",
        "security": "security_specialist",
    }.get(category, "retention_specialist")
    return handoff_command(current_agent="triage", target_agent=target, update=patch, reason=_category_label(str(category)))


def specialist_node(name: str, category: str):
    def node(state: SupportState) -> Command:
        selected_category = str(state.get("category") or category)
        risk_level = str(state.get("risk_level") or ("high" if selected_category == "security" else "low"))
        bundle = load_skill_bundle(select_skill_names(selected_category, risk_level))
        return handoff_command(
            current_agent=name,
            target_agent="reply_writer",
            update={
                "category": selected_category,
                "skill_names": bundle.names,
                "skill_instructions": bundle.prompt,
                "allowed_tools": sorted(bundle.allowed_tools),
                "policy_notes": [
                    f"{skill_name}: {description}"
                    for skill_name, description in zip(bundle.names, bundle.descriptions, strict=True)
                ],
            },
            reason=f"{_category_label(selected_category)}上下文已准备",
        )

    return node


def reply_writer_node(state: SupportState) -> Command:
    patch = draft_node(state)
    return handoff_command(current_agent="reply_writer", target_agent="reviewer", update=patch, reason="草稿已准备")


def reviewer_node(state: SupportState) -> dict[str, Any]:
    return review_node(state)


def build_handoff_graph():
    graph = StateGraph(SupportState)
    graph.add_node("context", load_context_node)
    graph.add_node("triage", triage_handoff_node, destinations=tuple(ALLOWED_HANDOFFS["triage"]))
    graph.add_node("billing_specialist", specialist_node("billing_specialist", "billing"), destinations=("reply_writer",))
    graph.add_node("technical_specialist", specialist_node("technical_specialist", "technical"), destinations=("reply_writer",))
    graph.add_node("security_specialist", specialist_node("security_specialist", "security"), destinations=("reply_writer",))
    graph.add_node("retention_specialist", specialist_node("retention_specialist", "retention"), destinations=("reply_writer",))
    graph.add_node("reply_writer", reply_writer_node, destinations=("reviewer",))
    graph.add_node("reviewer", reviewer_node)
    graph.add_edge(START, "context")
    graph.add_edge("context", "triage")
    graph.add_edge("reviewer", END)
    return graph.compile()


def _agent_label(agent: str) -> str:
    return AGENT_LABELS.get(agent, agent)


def _category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category, category)
