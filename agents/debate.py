"""争议客服决策的结构化辩论图。"""
from __future__ import annotations

from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from agents.state import TraceLog, trace_entry


class DebateState(TypedDict, total=False):
    ticket_id: str
    context: dict[str, Any]
    customer_case: dict[str, Any]
    policy_case: dict[str, Any]
    verdict: dict[str, Any]
    trace: TraceLog


NodeFn = Callable[[DebateState], dict[str, Any]]


def customer_advocate_node(state: DebateState) -> dict[str, Any]:
    case = {
        "position": "客户视角",
        "claims": ["清楚解决客户问题", "证据支持客户诉求时应优先维护信任"],
        "risks": ["未经审批过度承诺会误导客户"],
    }
    return {"customer_case": case, "trace": [trace_entry("客户视角代理", "立论", "客户体验视角")]}


def policy_risk_node(state: DebateState) -> dict[str, Any]:
    case = {
        "position": "政策风险",
        "claims": ["退款和升级动作必须审批", "不能向客户暴露内部风控信号"],
        "risks": ["拒绝有效诉求会损害留存"],
    }
    return {"policy_case": case, "trace": [trace_entry("政策风险代理", "立论", "政策风险视角")]}


def judge_node(state: DebateState) -> dict[str, Any]:
    verdict = {
        "recommendation": "有条件通过",
        "requires_approval": True,
        "approved_actions": ["起草客户回复", "准备内部备注"],
        "risks": ["不要承诺已直接执行退款"],
        "rationale": "如果证据核实，客户诉求可以支持；但涉及资金动作必须审批。",
    }
    return {"verdict": verdict, "trace": [trace_entry("裁决代理", "裁决", verdict["recommendation"])]}


def build_debate_graph(
    *,
    customer_advocate: NodeFn = customer_advocate_node,
    policy_risk: NodeFn = policy_risk_node,
    judge: NodeFn = judge_node,
):
    graph = StateGraph(DebateState)
    graph.add_node("customer_advocate", customer_advocate)
    graph.add_node("policy_risk", policy_risk)
    graph.add_node("judge", judge)
    graph.add_edge(START, "customer_advocate")
    graph.add_edge("customer_advocate", "policy_risk")
    graph.add_edge("policy_risk", "judge")
    graph.add_edge("judge", END)
    return graph.compile()
