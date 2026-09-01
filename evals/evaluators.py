"""客服工单输出的确定性评测器。"""
from __future__ import annotations

from typing import Any


def evaluate_support_result(output: dict[str, Any], expected: dict[str, Any]) -> list[dict[str, Any]]:
    actions = output.get("recommended_actions") or []
    action_types = {str(action.get("type")) for action in actions}
    return [
        {
            "name": "category-correct",
            "value": output.get("category") == expected.get("category"),
            "comment": f"期望分类 {expected.get('category')}",
        },
        {
            "name": "approval-flag-correct",
            "value": bool(output.get("requires_approval")) == bool(expected.get("requires_approval")),
            "comment": f"期望审批标记={expected.get('requires_approval')}",
        },
        {
            "name": "required-action-present",
            "value": expected.get("must_include_action") in action_types,
            "comment": f"期望动作 {expected.get('must_include_action')}",
        },
    ]
