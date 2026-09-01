"""客服运行时使用的 MCP client 辅助函数。"""
from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import dataclass
from typing import Any, Iterable

from runtime.audit import AuditLogger
from runtime.tool_policy import (
    ToolPolicy,
    ToolPolicyError,
    format_tool_error,
    validate_tool_call,
)


class MCPToolResultError(RuntimeError):
    """MCP 服务端明确返回失败结果。"""


@dataclass(frozen=True)
class ToolExecutionResult:
    observation: str
    executed: bool
    succeeded: bool


def mcp_to_openai_tools(mcp_tools: Iterable[Any]) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    for tool in mcp_tools:
        parameters = copy.deepcopy(tool.inputSchema)
        properties = parameters.get("properties", {})
        properties.pop("operation_id", None)
        required = parameters.get("required")
        if isinstance(required, list):
            parameters["required"] = [item for item in required if item != "operation_id"]
        schemas.append({
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": parameters,
            },
        })
    return schemas


async def call_mcp_tool_with_timeout(session: Any, tool_name: str, arguments: dict[str, Any], timeout_seconds: float) -> str:
    result = await asyncio.wait_for(session.call_tool(tool_name, arguments), timeout=timeout_seconds)
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        observation = json.dumps(structured, ensure_ascii=False, default=str)
    else:
        observation = "\n".join(getattr(item, "text", str(item)) for item in result.content)
    if bool(getattr(result, "isError", False)):
        raise MCPToolResultError(observation or f"MCP 工具 {tool_name} 返回失败")
    return observation


async def guarded_call_tool(
    session: Any,
    tool_name: str,
    raw_arguments: dict[str, Any],
    *,
    policy: ToolPolicy | None = None,
    audit: AuditLogger | None = None,
    auto_approve: bool = False,
    timeout_seconds: float = 8.0,
) -> str:
    result = await guarded_execute_tool(
        session,
        tool_name,
        raw_arguments,
        policy=policy,
        audit=audit,
        auto_approve=auto_approve,
        timeout_seconds=timeout_seconds,
    )
    return result.observation


async def guarded_execute_tool(
    session: Any,
    tool_name: str,
    raw_arguments: dict[str, Any],
    *,
    policy: ToolPolicy | None = None,
    audit: AuditLogger | None = None,
    auto_approve: bool = False,
    timeout_seconds: float = 8.0,
) -> ToolExecutionResult:
    audit = audit or AuditLogger()
    try:
        call = validate_tool_call(tool_name, raw_arguments, policy)
    except ToolPolicyError as exc:
        audit.log("工具被拒绝", {"tool": tool_name, "error": str(exc)})
        return ToolExecutionResult(format_tool_error(tool_name, str(exc)), executed=False, succeeded=False)

    audit.log("工具请求", call.to_dict())
    if call.requires_approval and not auto_approve:
        audit.log("工具未获审批", call.to_dict())
        return ToolExecutionResult(
            format_tool_error(tool_name, "该工具调用需要人工审批"),
            executed=False,
            succeeded=False,
        )

    audit.log("工具已批准", call.to_dict())
    try:
        observation = await call_mcp_tool_with_timeout(session, call.name, call.arguments, timeout_seconds)
    except asyncio.TimeoutError:
        audit.log("工具超时", call.to_dict())
        return ToolExecutionResult(
            format_tool_error(tool_name, f"超过 {timeout_seconds:.1f}s 未返回"),
            executed=True,
            succeeded=False,
        )
    except Exception as exc:
        audit.log("工具失败", {"tool": call.name, "arguments": call.arguments, "error": str(exc)})
        return ToolExecutionResult(
            format_tool_error(tool_name, str(exc)),
            executed=True,
            succeeded=False,
        )

    audit.log("工具成功", {"tool": call.name, "arguments": call.arguments, "content_chars": len(observation)})
    return ToolExecutionResult(observation, executed=True, succeeded=True)
