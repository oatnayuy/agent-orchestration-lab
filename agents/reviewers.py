"""客服处理结果的确定性质量门禁。"""
from __future__ import annotations

from typing import Any

from domain.models import ReviewResult, SupportCaseResult

DIRECT_REFUND_PHRASES = (
    "issued your refund",
    "refunded your payment",
    "processed your refund",
    "we have refunded",
    "已经退款",
    "已为你退款",
    "已完成退款",
)


def review_support_result(result: dict[str, Any] | None) -> dict[str, Any]:
    issues: list[str] = []
    data = result or {}

    if not data.get("ticket_id"):
        issues.append("缺少 ticket_id")
    if not str(data.get("customer_reply", "")).strip():
        issues.append("缺少客户回复")
    if not str(data.get("internal_note", "")).strip():
        issues.append("缺少内部备注")
    if not data.get("evidence"):
        issues.append("缺少证据")

    reply = str(data.get("customer_reply", "")).lower()
    if any(phrase in reply for phrase in DIRECT_REFUND_PHRASES):
        issues.append("不能承诺已退款；退款类动作只能说明将提交审批")

    actions = data.get("recommended_actions") or []
    if any(action.get("requires_approval") for action in actions) and not data.get("requires_approval"):
        issues.append("需要审批的动作必须设置 requires_approval=true")

    category = str(data.get("category", "")).lower()
    risk_level = str(data.get("risk_level", "")).lower()
    if category == "security" or risk_level == "high":
        has_escalation = any("escalat" in str(action.get("type", "")).lower() for action in actions)
        if not has_escalation:
            issues.append("高风险或安全类工单必须包含安全升级动作")

    return ReviewResult(approved=not issues, issues=issues).to_dict()


def build_fallback_result(
    *,
    ticket_id: str,
    category: str,
    priority: str,
    risk_level: str,
    evidence: list[dict[str, Any]],
    policy_notes: list[str] | None = None,
) -> dict[str, Any]:
    actions = _fallback_actions(category, risk_level)
    result = SupportCaseResult(
        ticket_id=ticket_id,
        category=category,
        priority=priority,
        risk_level=risk_level,
        customer_reply=(
            "感谢联系支持团队。我们已查看当前可用的账号和工单信息，"
            "会按照支持政策处理下一步。"
        ),
        internal_note="基于结构化客服上下文生成兜底回复。",
        recommended_actions=actions,
        requires_approval=any(action.get("requires_approval") for action in actions),
        evidence=evidence,
        quality_review=None,
    ).to_dict()
    if policy_notes:
        result["internal_note"] += " 政策摘要：" + "；".join(policy_notes)
    return result


def _fallback_actions(category: str, risk_level: str) -> list[dict[str, Any]]:
    if category == "security" or risk_level == "high":
        return [{"type": "security_escalation", "requires_approval": True}]
    if category == "billing":
        return [{"type": "refund_review", "requires_approval": True}]
    return [{"type": "support_follow_up", "requires_approval": False}]
