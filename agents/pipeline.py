"""标准客服工单处理的固定 SOP 图。"""
from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from agents.reviewers import build_fallback_result, review_support_result
from agents.state import NodeFn, SupportState, evidence_item, trace_entry
from runtime.skills import load_skill_bundle, select_skill_names

CATEGORY_LABELS = {
    "billing": "账务",
    "security": "安全",
    "technical": "技术",
    "retention": "留存",
    "general": "通用",
}

PRIORITY_LABELS = {
    "low": "低",
    "normal": "普通",
    "high": "高",
    "urgent": "紧急",
}

RISK_LABELS = {
    "low": "低风险",
    "medium": "中风险",
    "high": "高风险",
}


def load_context_node(state: SupportState) -> dict[str, Any]:
    ticket_id = state["ticket_id"]
    ticket = state.get("ticket") or {
        "id": ticket_id,
        "customer_id": "unknown",
        "subject": "客服请求",
        "body": "",
        "category": "general",
        "priority": "normal",
    }
    evidence = list(state.get("evidence", [])) or [
        evidence_item("ticket", ticket_id, ticket.get("subject", "")),
    ]
    return {
        "ticket": ticket,
        "evidence": evidence,
        "trace": [trace_entry("上下文", "已加载", ticket_id)],
    }


def triage_node(state: SupportState) -> dict[str, Any]:
    ticket = state.get("ticket") or {}
    text = f"{ticket.get('subject', '')} {ticket.get('body', '')}".lower()
    category = str(ticket.get("category") or _classify_category(text))
    priority = str(ticket.get("priority") or _priority_for(category, text))
    risk_level = _risk_for(category, text)
    return {
        "category": category,
        "priority": priority,
        "risk_level": risk_level,
        "trace": [
            trace_entry(
                "分诊",
                "已分类",
                f"{_category_label(category)}/{_priority_label(priority)}/{_risk_label(risk_level)}",
            )
        ],
    }


def load_skills_node(state: SupportState) -> dict[str, Any]:
    category = state.get("category", "general")
    risk = state.get("risk_level", "low")
    bundle = load_skill_bundle(select_skill_names(category, risk))
    return {
        "skill_names": bundle.names,
        "skill_instructions": bundle.prompt,
        "allowed_tools": sorted(bundle.allowed_tools),
        "policy_notes": [
            f"{name}: {description}"
            for name, description in zip(bundle.names, bundle.descriptions, strict=True)
        ],
        "trace": [trace_entry("技能", "已加载", ", ".join(bundle.names))],
    }


def draft_node(state: SupportState) -> dict[str, Any]:
    result = build_fallback_result(
        ticket_id=state["ticket_id"],
        category=state.get("category", "general"),
        priority=state.get("priority", "normal"),
        risk_level=state.get("risk_level", "low"),
        evidence=list(state.get("evidence", [])),
        policy_notes=list(state.get("policy_notes", [])),
    )
    return {
        "result": result,
        "trace": [trace_entry("撰写", "已起草", _category_label(result["category"]))],
    }


def review_node(state: SupportState) -> dict[str, Any]:
    review = review_support_result(state.get("result"))
    result = dict(state.get("result") or {})
    result["quality_review"] = review
    return {
        "result": result,
        "review": review,
        "trace": [trace_entry("质检", "通过" if review["approved"] else "退回", "；".join(review["issues"]))],
    }


def revise_node(state: SupportState) -> dict[str, Any]:
    result = dict(state.get("result") or {})
    issues = (state.get("review") or {}).get("issues", [])
    reply = result.get("customer_reply") or "感谢联系支持团队。"
    result["customer_reply"] = (
        reply.replace("issued your refund", "将退款申请提交审批")
        .replace("refunded your payment", "将退款申请提交审批")
        .replace("已经退款", "将退款申请提交审批")
        .replace("已完成退款", "将退款申请提交审批")
    )
    result["internal_note"] = (result.get("internal_note") or "") + f" 根据质检意见修订：{'；'.join(issues)}"
    return {
        "result": result,
        "revision_count": state.get("revision_count", 0) + 1,
        "trace": [trace_entry("修订", "已修订", "；".join(issues))],
    }


def build_pipeline_graph(
    *,
    load_context: NodeFn = load_context_node,
    triage: NodeFn = triage_node,
    load_skills: NodeFn = load_skills_node,
    draft: NodeFn = draft_node,
    review: NodeFn = review_node,
    revise: NodeFn = revise_node,
    max_revisions: int = 2,
):
    graph = StateGraph(SupportState)
    graph.add_node("context", load_context)
    graph.add_node("triage", triage)
    graph.add_node("skills", load_skills)
    graph.add_node("writer", draft)
    graph.add_node("reviewer", review)
    graph.add_node("reviser", revise)
    graph.add_edge(START, "context")
    graph.add_edge("context", "triage")
    graph.add_edge("triage", "skills")
    graph.add_edge("skills", "writer")
    graph.add_edge("writer", "reviewer")
    graph.add_conditional_edges(
        "reviewer",
        lambda state: "done"
        if (state.get("review") or {}).get("approved") or state.get("revision_count", 0) >= max_revisions
        else "revise",
        {"revise": "reviser", "done": END},
    )
    graph.add_edge("reviser", "reviewer")
    return graph.compile()


def _classify_category(text: str) -> str:
    if any(token in text for token in ("login", "account takeover", "privacy", "unauthorized", "security", "登录", "盗用", "未授权", "隐私", "安全", "邮箱被修改")):
        return "security"
    if any(token in text for token in ("refund", "charge", "invoice", "billing", "payment", "退款", "扣费", "发票", "账单", "支付")):
        return "billing"
    if any(token in text for token in ("bug", "error", "api", "integration", "故障", "错误", "接口", "集成", "无法")):
        return "technical"
    return "general"


def _priority_for(category: str, text: str) -> str:
    if category == "security":
        return "urgent"
    if category == "billing" and any(token in text for token in ("duplicate", "重复", "重复扣费")):
        return "high"
    return "normal"


def _risk_for(category: str, text: str) -> str:
    if category == "security":
        return "high"
    if category == "billing" and any(token in text for token in ("duplicate", "refund", "charge", "重复", "退款", "扣费")):
        return "medium"
    return "low"


def _category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category, category)


def _priority_label(priority: str) -> str:
    return PRIORITY_LABELS.get(priority, priority)


def _risk_label(risk_level: str) -> str:
    return RISK_LABELS.get(risk_level, risk_level)
