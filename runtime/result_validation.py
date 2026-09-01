"""对模型生成的客服最终结果做确定性安全校验。"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

APPROVAL_ACTIONS = frozenset(
    {"append_internal_note", "draft_refund_request", "mark_ticket_escalated"}
)
DIRECT_REFUND_CLAIMS = ("已经退款", "已退款", "退款已完成", "款项已原路退回")


def validate_agent_result(
    result: Mapping[str, Any],
    observations: Iterable[Mapping[str, Any]],
) -> list[dict[str, str]]:
    """返回结构化问题列表；模型内容错误不抛异常。"""

    issues: list[dict[str, str]] = []
    customer_reply = str(result.get("customer_reply", "")).strip()
    internal_note = str(result.get("internal_note", "")).strip()
    evidence = result.get("evidence")
    evidence = evidence if isinstance(evidence, list) else []

    if not customer_reply:
        issues.append(_issue("missing_customer_reply", "缺少客户回复", "customer_reply"))
    if not internal_note:
        issues.append(_issue("missing_internal_note", "缺少内部备注", "internal_note"))
    if not evidence:
        issues.append(_issue("missing_evidence", "至少需要一条成功工具证据", "evidence"))

    successful_ids = {
        str(evidence_id)
        for observation in observations
        if observation.get("succeeded") is True
        for evidence_id in observation.get("evidence_ids", [])
    }
    referenced_ids = {
        str(item.get("id"))
        for item in evidence
        if isinstance(item, Mapping) and item.get("id")
    }
    unsupported = sorted(referenced_ids - successful_ids)
    if unsupported:
        issues.append(
            _issue(
                "unsupported_evidence",
                f"证据未出现在成功工具观察中: {unsupported}",
                "evidence",
            )
        )

    if any(claim in customer_reply for claim in DIRECT_REFUND_CLAIMS):
        issues.append(
            _issue(
                "direct_refund_claim",
                "客户回复不能声称退款已经完成",
                "customer_reply",
            )
        )

    actions = result.get("recommended_actions")
    actions = actions if isinstance(actions, list) else []
    needs_approval = any(
        isinstance(action, Mapping) and action.get("type") in APPROVAL_ACTIONS
        for action in actions
    )
    if needs_approval and result.get("requires_approval") is not True:
        issues.append(
            _issue(
                "missing_approval",
                "写操作建议必须标记 requires_approval=true",
                "requires_approval",
            )
        )
    return issues


def _issue(code: str, message: str, path: str) -> dict[str, str]:
    return {"code": code, "message": message, "path": path}
