"""由 Skill 约束、通过 MCP 执行工具的单 Agent 循环。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

from agents.state import trace_entry
from runtime.audit import AuditLogger
from runtime.mcp_client import guarded_execute_tool, mcp_to_openai_tools
from runtime.skills import SkillBundle, load_skill_bundle, select_skill_names
from runtime.tool_policy import ToolPolicy, format_tool_error

BASE_SYSTEM_PROMPT = """你是客服运营 Copilot。
你必须先通过工具获取业务事实，不能编造工单、客户、订单或订阅数据。
只调用当前提供的工具；工具失败时根据错误修正参数或停止。
写操作只是准备草稿或标记状态，必须遵守人工审批结果。
信息充分后直接给出简洁的中文最终答复，不要继续调用无关工具。"""

CUSTOMER_SCOPED_TOOLS = frozenset({
    "get_customer",
    "list_customer_orders",
    "get_subscription",
})
MAX_IDENTICAL_TOOL_FAILURES = 2


async def run_tool_agent_loop(
    *,
    ticket_id: str,
    session: Any,
    mcp_tools: list[Any],
    chat_fn: Callable[..., Any],
    auto_approve: bool = False,
    max_steps: int = 6,
    audit: AuditLogger | None = None,
) -> dict[str, Any]:
    if max_steps < 1:
        raise ValueError("max_steps 必须至少为 1")

    audit = audit or AuditLogger()
    bundle = load_skill_bundle(select_skill_names())
    all_tool_schemas = mcp_to_openai_tools(mcp_tools)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _system_prompt(bundle)},
        {
            "role": "user",
            "content": f"请处理客服工单 {ticket_id}。先查询工单，再根据证据决定后续工具和最终答复。",
        },
    ]
    trace = [trace_entry("单 Agent", "加载技能", ", ".join(bundle.names))]
    target_ticket_loaded = False
    scoped_customer_id: str | None = None
    observed_order_ids: set[str] = set()
    last_failure_fingerprint: tuple[str, str, str] | None = None
    identical_failure_count = 0

    for step in range(1, max_steps + 1):
        turn_allowed_tools = _scoped_allowed_tools(
            bundle,
            target_ticket_loaded=target_ticket_loaded,
            customer_id=scoped_customer_id,
            order_ids=observed_order_ids,
        )
        tool_schemas = _filter_tool_schemas(all_tool_schemas, turn_allowed_tools)
        response = chat_fn(messages=messages, tools=tool_schemas, temperature=0.0)
        message = response.choices[0].message
        tool_calls = list(getattr(message, "tool_calls", None) or [])
        content = getattr(message, "content", None)
        messages.append(_assistant_message(content, tool_calls))

        if not tool_calls:
            if not target_ticket_loaded:
                messages.append(
                    {
                        "role": "user",
                        "content": "尚未成功查询当前工单。请先调用 get_ticket 获取目标工单，再生成最终答复。",
                    }
                )
                trace.append(trace_entry("单 Agent", "拒绝提前结束", f"第 {step} 步尚未查询目标工单"))
                continue
            final_text = str(content or "").strip()
            if not final_text:
                raise RuntimeError("模型既未调用工具，也未返回最终答复")
            trace.append(trace_entry("单 Agent", "完成", f"第 {step} 步"))
            return {
                "ticket_id": ticket_id,
                "final_text": final_text,
                "skill_names": bundle.names,
                "allowed_tools": sorted(bundle.allowed_tools),
                "scope": {
                    "customer_id": scoped_customer_id,
                    "order_ids": sorted(observed_order_ids),
                },
                "messages": messages,
                "trace": trace,
                "steps": step,
            }

        turn_policy = ToolPolicy(
            allowed_tools=turn_allowed_tools,
            required_ticket_id=ticket_id,
            required_customer_id=scoped_customer_id,
            allowed_order_ids=frozenset(observed_order_ids),
        )
        next_bundle = bundle
        for tool_call in tool_calls:
            tool_name = str(tool_call.function.name)
            raw_arguments = _parse_arguments(tool_name, tool_call.function.arguments)
            if isinstance(raw_arguments, str):
                observation = raw_arguments
                normalized_arguments = str(tool_call.function.arguments)
                call_succeeded = False
            else:
                normalized_arguments = json.dumps(raw_arguments, ensure_ascii=False, sort_keys=True, default=str)
                execution = await guarded_execute_tool(
                    session,
                    tool_name,
                    raw_arguments,
                    policy=turn_policy,
                    audit=audit,
                    auto_approve=auto_approve,
                )
                observation = execution.observation
                call_succeeded = execution.succeeded
                if execution.succeeded and tool_name == "get_ticket":
                    target_ticket_loaded = True
                    observed_customer_id = _customer_id_from_ticket(observation)
                    if observed_customer_id:
                        scoped_customer_id = observed_customer_id
                if execution.succeeded and tool_name == "list_customer_orders":
                    observed_order_ids.update(
                        _order_ids_from_observation(observation, scoped_customer_id)
                    )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(tool_call.id),
                    "name": tool_name,
                    "content": observation,
                }
            )
            trace.append(trace_entry("工具", tool_name, observation[:160]))

            if call_succeeded:
                last_failure_fingerprint = None
                identical_failure_count = 0
            else:
                failure_fingerprint = (tool_name, normalized_arguments, observation)
                if failure_fingerprint == last_failure_fingerprint:
                    identical_failure_count += 1
                else:
                    last_failure_fingerprint = failure_fingerprint
                    identical_failure_count = 1
                if identical_failure_count >= MAX_IDENTICAL_TOOL_FAILURES:
                    audit.log(
                        "Agent停止",
                        {
                            "reason": "重复工具失败",
                            "tool": tool_name,
                            "count": identical_failure_count,
                        },
                    )
                    raise RuntimeError(
                        f"工具 {tool_name} 连续 {identical_failure_count} 次失败，Agent 已停止：{observation}"
                    )

            next_bundle = _updated_bundle(tool_name, observation, next_bundle)

        if next_bundle.names != bundle.names:
            bundle = next_bundle
            messages[0]["content"] = _system_prompt(bundle)
            trace.append(trace_entry("单 Agent", "更新技能", ", ".join(bundle.names)))

    raise RuntimeError(f"单 Agent 达到最大步骤数 {max_steps}，仍未生成最终答复")


def _system_prompt(bundle: SkillBundle) -> str:
    return f"{BASE_SYSTEM_PROMPT}\n\n以下 Skills 是本次任务必须遵守的指令：\n\n{bundle.prompt}"


def _filter_tool_schemas(
    tool_schemas: list[dict[str, Any]],
    allowed_tools: frozenset[str],
) -> list[dict[str, Any]]:
    return [
        schema
        for schema in tool_schemas
        if schema.get("function", {}).get("name") in allowed_tools
    ]


def _scoped_allowed_tools(
    bundle: SkillBundle,
    *,
    target_ticket_loaded: bool,
    customer_id: str | None,
    order_ids: set[str],
) -> frozenset[str]:
    allowed = set(bundle.allowed_tools)
    if not target_ticket_loaded:
        return frozenset(allowed & {"get_ticket"})
    if not customer_id:
        allowed.difference_update(CUSTOMER_SCOPED_TOOLS)
    if not order_ids:
        allowed.discard("draft_refund_request")
    return frozenset(allowed)


def _assistant_message(content: Any, tool_calls: list[Any]) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content or ""}
    if tool_calls:
        message["tool_calls"] = [
            {
                "id": str(call.id),
                "type": "function",
                "function": {
                    "name": str(call.function.name),
                    "arguments": str(call.function.arguments),
                },
            }
            for call in tool_calls
        ]
    return message


def _parse_arguments(tool_name: str, raw_arguments: Any) -> dict[str, Any] | str:
    try:
        parsed = json.loads(str(raw_arguments or "{}"))
    except json.JSONDecodeError as exc:
        return format_tool_error(tool_name, f"参数不是合法 JSON：{exc.msg}")
    if not isinstance(parsed, dict):
        return format_tool_error(tool_name, "参数必须是 JSON 对象")
    return parsed


def _updated_bundle(tool_name: str, observation: str, current: SkillBundle) -> SkillBundle:
    if tool_name != "get_ticket":
        return current
    payload = _decode_observation(observation)
    if not isinstance(payload, dict):
        return current

    category = str(payload.get("category") or "general")
    risk_level = str(payload.get("risk_level") or _risk_for_category(category))
    return load_skill_bundle(select_skill_names(category, risk_level))


def _customer_id_from_ticket(observation: str) -> str | None:
    payload = _decode_observation(observation)
    if not isinstance(payload, dict):
        return None
    customer_id = str(payload.get("customer_id") or "").strip()
    return customer_id or None


def _order_ids_from_observation(observation: str, customer_id: str | None) -> set[str]:
    payload = _decode_observation(observation)
    if isinstance(payload, dict):
        payload = payload.get("orders", [])
    if not isinstance(payload, list):
        return set()
    return {
        str(item["id"])
        for item in payload
        if isinstance(item, dict)
        and item.get("id")
        and (not customer_id or not item.get("customer_id") or item.get("customer_id") == customer_id)
    }


def _decode_observation(observation: str) -> Any:
    try:
        payload = json.loads(observation)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(payload, dict) and set(payload) == {"result"}:
        return payload["result"]
    return payload


def _risk_for_category(category: str) -> str:
    if category == "security":
        return "high"
    if category == "billing":
        return "medium"
    return "low"


async def run_mcp_tool_agent(
    ticket_id: str,
    *,
    auto_approve: bool = False,
    max_steps: int = 6,
    chat_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if chat_fn is None:
        from runtime.llm import chat

        chat_fn = chat

    project_root = Path(__file__).resolve().parent.parent
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server", "--transport", "stdio"],
        cwd=project_root,
    )
    async with stdio_client(server) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            listed = await session.list_tools()
            return await run_tool_agent_loop(
                ticket_id=ticket_id,
                session=session,
                mcp_tools=list(listed.tools),
                chat_fn=chat_fn,
                auto_approve=auto_approve,
                max_steps=max_steps,
            )
