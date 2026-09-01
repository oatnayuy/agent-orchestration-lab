"""模型请求 MCP 工具调用时使用的客户端安全策略。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from domain.models import RiskTier, ValidatedToolCall

READ_TOOLS = frozenset({
    "get_ticket",
    "get_customer",
    "list_customer_orders",
    "get_subscription",
    "search_similar_tickets",
})

WRITE_TOOLS = frozenset({
    "append_internal_note",
    "draft_refund_request",
    "mark_ticket_escalated",
})


class ToolPolicyError(ValueError):
    """模型请求的工具调用违反本地策略时抛出。"""


@dataclass(frozen=True)
class ToolPolicy:
    allowed_tools: frozenset[str] = field(default_factory=lambda: READ_TOOLS | WRITE_TOOLS)
    required_ticket_id: str | None = None
    required_customer_id: str | None = None
    allowed_order_ids: frozenset[str] | None = None
    max_limit: int = 50
    max_text_length: int = 2_000


def validate_tool_call(
    tool_name: str,
    arguments: dict[str, Any],
    policy: ToolPolicy | None = None,
) -> ValidatedToolCall:
    policy = policy or ToolPolicy()
    if tool_name not in policy.allowed_tools:
        raise ToolPolicyError(f"工具 {tool_name} 不在允许列表：{sorted(policy.allowed_tools)}")

    risk_tier: RiskTier = "write" if tool_name in WRITE_TOOLS else "read"
    requires_approval = risk_tier == "write"

    if tool_name == "get_ticket":
        normalized = {"ticket_id": _required_text(arguments, "ticket_id", policy)}
    elif tool_name == "get_customer":
        normalized = {"customer_id": _required_text(arguments, "customer_id", policy)}
    elif tool_name == "list_customer_orders":
        normalized = {
            "customer_id": _required_text(arguments, "customer_id", policy),
            "limit": _clamp_limit(arguments.get("limit", 10), policy.max_limit),
        }
    elif tool_name == "get_subscription":
        normalized = {"customer_id": _required_text(arguments, "customer_id", policy)}
    elif tool_name == "search_similar_tickets":
        normalized = {
            "customer_id": _required_text(arguments, "customer_id", policy),
            "query": _required_text(arguments, "query", policy),
            "limit": _clamp_limit(arguments.get("limit", 5), policy.max_limit),
        }
    elif tool_name == "append_internal_note":
        normalized = {
            "ticket_id": _required_text(arguments, "ticket_id", policy),
            "note": _required_text(arguments, "note", policy),
        }
    elif tool_name == "draft_refund_request":
        normalized = {
            "ticket_id": _required_text(arguments, "ticket_id", policy),
            "order_id": _required_text(arguments, "order_id", policy),
            "amount_cents": _positive_int(arguments.get("amount_cents"), "amount_cents"),
            "reason": _required_text(arguments, "reason", policy),
        }
    elif tool_name == "mark_ticket_escalated":
        normalized = {
            "ticket_id": _required_text(arguments, "ticket_id", policy),
            "reason": _required_text(arguments, "reason", policy),
        }
    else:
        raise ToolPolicyError(f"工具 {tool_name} 没有对应的参数校验器")

    ticket_id = normalized.get("ticket_id")
    if policy.required_ticket_id and ticket_id and ticket_id != policy.required_ticket_id:
        raise ToolPolicyError(
            f"ticket_id 必须与当前工单 {policy.required_ticket_id} 一致，不能操作 {ticket_id}"
        )
    customer_id = normalized.get("customer_id")
    if policy.required_customer_id and customer_id and customer_id != policy.required_customer_id:
        raise ToolPolicyError(
            f"customer_id 必须与当前客户 {policy.required_customer_id} 一致，不能读取 {customer_id}"
        )
    order_id = normalized.get("order_id")
    if policy.allowed_order_ids is not None and order_id and order_id not in policy.allowed_order_ids:
        raise ToolPolicyError(f"订单 {order_id} 不在当前工单已查询的订单集合中")

    if risk_tier == "write":
        normalized["operation_id"] = _required_text(arguments, "operation_id", policy)

    return ValidatedToolCall(
        name=tool_name,
        arguments=normalized,
        risk_tier=risk_tier,
        requires_approval=requires_approval,
    )


def format_tool_error(tool_name: str, error: str) -> str:
    return f"工具 {tool_name} 调用失败：{error}。请修正参数后重试；不要编造业务数据。"


def _required_text(arguments: dict[str, Any], field_name: str, policy: ToolPolicy) -> str:
    value = str(arguments.get(field_name, "")).strip()
    if not value:
        raise ToolPolicyError(f"{field_name} 不能为空")
    if len(value) > policy.max_text_length:
        raise ToolPolicyError(f"{field_name} 不能超过 {policy.max_text_length} 个字符")
    return value


def _positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ToolPolicyError(f"{field_name} 必须是整数")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ToolPolicyError(f"{field_name} 必须是整数") from exc
    if number <= 0:
        raise ToolPolicyError(f"{field_name} 必须是正整数")
    return number


def _clamp_limit(value: Any, max_limit: int) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError) as exc:
        raise ToolPolicyError("limit 必须是整数") from exc
    return max(1, min(limit, max_limit))
