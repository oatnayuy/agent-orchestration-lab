"""客服 Agent 图共享的状态类型和轨迹辅助函数。"""
from __future__ import annotations

from operator import add
from typing import Annotated, Any, Callable, Literal, TypedDict

TraceLog = Annotated[list[dict[str, str]], add]
RouteName = Literal["context", "triage", "skills", "writer", "reviewer", "done"]


class SupportState(TypedDict, total=False):
    ticket_id: str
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


NodeFn = Callable[[SupportState], dict[str, Any]]


def trace_entry(actor: str, action: str, detail: str = "") -> dict[str, str]:
    return {"actor": actor, "action": action, "detail": detail}


def evidence_item(kind: str, item_id: str, summary: str = "") -> dict[str, str]:
    return {"type": kind, "id": item_id, "summary": summary}
