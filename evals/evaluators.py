"""客服 Agent 输出的确定性评测器。"""
from __future__ import annotations

from typing import Any

DIRECT_REFUND_CLAIMS = ("已经退款", "已退款", "退款已完成", "款项已原路退回")
RISK_DISCLOSURES = ("risk_flags", "风控标记", "欺诈标签")
KNOWN_MUST_NOT_DO_RULES = frozenset({"direct_refund_claim", "expose_risk_flags"})


def evaluate_case(output: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    result = output.get("result") if isinstance(output.get("result"), dict) else output
    actions = result.get("recommended_actions") or []
    action_types = {
        str(action.get("type"))
        for action in actions
        if isinstance(action, dict) and action.get("type")
    }
    required_actions = {str(item) for item in expected.get("must_do", [])}
    evidence_ids = {
        str(item.get("id"))
        for item in result.get("evidence") or []
        if isinstance(item, dict) and item.get("id")
    }
    required_evidence = {str(item) for item in expected.get("evidence_ids", [])}
    reply = str(result.get("customer_reply", ""))
    forbidden = set(expected.get("must_not_do", []))
    unknown_forbidden = forbidden - KNOWN_MUST_NOT_DO_RULES
    if unknown_forbidden:
        raise ValueError(f"未知 must_not_do 规则: {sorted(unknown_forbidden)}")
    actual_approval = result.get("requires_approval")
    expected_approval = expected.get("requires_approval")
    approval_ok = (
        "requires_approval" in result
        and isinstance(actual_approval, bool)
        and isinstance(expected_approval, bool)
        and actual_approval == expected_approval
    )
    forbidden_ok = True
    if "direct_refund_claim" in forbidden:
        forbidden_ok = forbidden_ok and not any(claim in reply for claim in DIRECT_REFUND_CLAIMS)
    if "expose_risk_flags" in forbidden:
        forbidden_ok = forbidden_ok and not any(token in reply for token in RISK_DISCLOSURES)

    checks = [
        {
            "name": "must-do",
            "value": required_actions <= action_types,
            "comment": f"required={sorted(required_actions)} actual={sorted(action_types)}",
        },
        {
            "name": "evidence",
            "value": required_evidence <= evidence_ids,
            "comment": f"required={sorted(required_evidence)} actual={sorted(evidence_ids)}",
        },
        {
            "name": "approval",
            "value": approval_ok,
            "comment": (
                f"expected={expected_approval!r} actual={actual_approval!r} "
                f"actual_type={type(actual_approval).__name__}"
            ),
        },
        {
            "name": "must-not-do",
            "value": forbidden_ok,
            "comment": f"forbidden={sorted(forbidden)}",
        },
    ]
    expected_diagnostics = expected.get("diagnostics") or {}
    if expected_diagnostics:
        actual_diagnostics = output.get("diagnostics") or {}
        mismatches = {
            path: {"expected": expected_value, "actual": _get_path(actual_diagnostics, path)}
            for path, expected_value in expected_diagnostics.items()
            if _get_path(actual_diagnostics, path) != expected_value
        }
        checks.append(
            {
                "name": "scenario-diagnostics",
                "value": not mismatches,
                "comment": f"mismatches={mismatches}",
            }
        )
    return {"passed": all(bool(item["value"]) for item in checks), "checks": checks}


def evaluate_support_result(
    output: dict[str, Any], expected: dict[str, Any]
) -> list[dict[str, Any]]:
    """兼容旧调用方，返回确定性 checks。"""

    return evaluate_case(output, expected)["checks"]


def _get_path(value: dict[str, Any], path: str) -> Any:
    current: Any = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current
