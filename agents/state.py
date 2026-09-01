"""客服 Agent 图共享的状态类型和轨迹辅助函数。"""
from __future__ import annotations

from operator import add
from typing import Annotated, Any, Callable, Literal, TypedDict

TraceLog = Annotated[list[dict[str, str]], add]
RouteName = Literal["context", "triage", "skills", "writer", "reviewer", "done"]


class SupportState(TypedDict, total=False):
    ticket_id: str
    customer_id: str | None
    allowed_order_ids: list[str]
    ticket: dict[str, Any] | None
    customer: dict[str, Any] | None
    orders: list[dict[str, Any]]
    subscription: dict[str, Any] | None
    similar_tickets: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    category: str
    priority: str
    risk_level: str
    skill_names: list[str]
    skill_instructions: str
    allowed_tools: list[str]
    policy_notes: list[str]
    result: dict[str, Any] | None
    review: dict[str, Any] | None
    route: dict[str, Any]
    revision_count: int
    debate: dict[str, Any]
    trace: TraceLog


class AgentSessionState(TypedDict, total=False):
    """单个 Agent 私有的可 Checkpoint 会话状态。"""

    run_id: str
    agent_name: str
    ticket_id: str
    request: str
    customer_id: str | None
    allowed_order_ids: list[str]
    allowed_tools: list[str]
    skill_names: list[str]
    messages: list[dict[str, Any]]
    observations: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    step_count: int
    repeated_failure_key: str | None
    repeated_failure_count: int
    pending_tool_calls: list[dict[str, Any]]
    result: dict[str, Any] | None
    validation_issues: list[dict[str, str]]
    metrics: dict[str, Any]
    started_at: float
    trace: TraceLog


class CaseState(TypedDict, total=False):
    """编排图共享的结构化工单状态。"""

    run_id: str
    mode: str
    scenario: str
    ticket_id: str
    request: str
    ticket: dict[str, Any] | None
    customer: dict[str, Any] | None
    orders: list[dict[str, Any]]
    subscription: dict[str, Any] | None
    evidence: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    agent_results: dict[str, dict[str, Any]]
    handoff: dict[str, Any] | None
    pending_action: dict[str, Any] | None
    result: dict[str, Any] | None
    metrics: dict[str, Any]
    trace: TraceLog


NodeFn = Callable[[SupportState], dict[str, Any]]


def trace_entry(actor: str, action: str, detail: str = "") -> dict[str, str]:
    return {"actor": actor, "action": action, "detail": detail}


def evidence_item(kind: str, item_id: str, summary: str = "") -> dict[str, str]:
    return {"type": kind, "id": item_id, "summary": summary}
