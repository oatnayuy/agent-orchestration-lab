"""可 Checkpoint 的共享 Agent decide → tool → observe → finish Subgraph。"""
from __future__ import annotations

import inspect
import hashlib
import json
import time
from typing import Any, Awaitable, Callable, Mapping, Protocol

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from agents.state import AgentSessionState, trace_entry
from runtime.agent_spec import AgentSpec
from domain.models import PendingAction
from runtime.mcp_client import ToolExecutionResult
from runtime.result_validation import validate_agent_result
from runtime.telemetry import empty_metrics, finish_metrics, record_model_call, record_tool_call
from runtime.tool_policy import WRITE_TOOLS, format_tool_error


class ToolExecutor(Protocol):
    def schemas(self, allowed_tools: frozenset[str]) -> list[dict[str, Any]]: ...

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        state: dict[str, Any],
    ) -> ToolExecutionResult: ...


ChatFn = Callable[..., Any | Awaitable[Any]]
CapabilityUpdater = Callable[
    [dict[str, Any], dict[str, Any]],
    Mapping[str, Any] | None,
]


def initial_agent_state(
    spec: AgentSpec,
    run_id: str,
    ticket_id: str,
    *,
    request: str = "",
    verified_evidence: list[dict[str, Any]] | None = None,
    allowed_tools: frozenset[str] | None = None,
) -> AgentSessionState:
    evidence = list(verified_evidence or [])
    observations: list[dict[str, Any]] = []
    if evidence:
        observations.append(
            {
                "tool": "__upstream__",
                "tool_call_id": "upstream-evidence",
                "arguments": {},
                "content": json.dumps(evidence, ensure_ascii=False, default=str),
                "executed": False,
                "succeeded": True,
                "evidence_ids": [str(item["id"]) for item in evidence if item.get("id")],
            }
        )
    messages = [
        {"role": "system", "content": spec.system_prompt},
        {
            "role": "user",
            "content": (
                f"请处理工单 {ticket_id}。所有最终答复必须是 JSON 对象，包含 "
                "customer_reply、internal_note、evidence、recommended_actions、"
                "requires_approval。"
            ),
        },
    ]
    if request:
        messages.append({"role": "user", "content": f"用户请求：{request}"})
    return {
        "run_id": run_id,
        "agent_name": spec.name,
        "ticket_id": ticket_id,
        "request": request,
        "customer_id": None,
        "allowed_order_ids": [],
        "allowed_tools": sorted(allowed_tools if allowed_tools is not None else spec.allowed_tools),
        "skill_names": list(spec.skill_names),
        "messages": messages,
        "observations": observations,
        "evidence": evidence,
        "step_count": 0,
        "repeated_failure_key": None,
        "repeated_failure_count": 0,
        "pending_tool_calls": [],
        "result": None,
        "validation_issues": [],
        "metrics": empty_metrics(),
        "started_at": time.monotonic(),
        "trace": [trace_entry(spec.name, "开始", ticket_id)],
    }


def build_agent_subgraph(
    spec: AgentSpec,
    *,
    chat_fn: ChatFn,
    tool_executor: ToolExecutor,
    capability_updater: CapabilityUpdater | None = None,
) -> StateGraph:
    async def decide(state: AgentSessionState) -> dict[str, Any]:
        response = chat_fn(
            messages=list(state.get("messages", [])),
            tools=tool_executor.schemas(frozenset(state.get("allowed_tools", spec.allowed_tools))),
            temperature=spec.temperature,
        )
        if inspect.isawaitable(response):
            response = await response
        normalized = _normalize_response(response)
        assistant = {
            "role": "assistant",
            "content": normalized["content"],
        }
        if normalized["tool_calls"]:
            assistant["tool_calls"] = normalized["tool_calls"]
        return {
            "messages": [*state.get("messages", []), assistant],
            "pending_tool_calls": normalized["tool_calls"],
            "step_count": int(state.get("step_count", 0)) + 1,
            "metrics": record_model_call(state.get("metrics", empty_metrics()), normalized["usage"]),
            "trace": [trace_entry(spec.name, "决策", f"第 {int(state.get('step_count', 0)) + 1} 步")],
        }

    async def execute_tools(state: AgentSessionState) -> dict[str, Any]:
        messages = list(state.get("messages", []))
        observations = list(state.get("observations", []))
        evidence = list(state.get("evidence", []))
        metrics = dict(state.get("metrics", empty_metrics()))
        trace = list(state.get("trace", []))
        failure_key = state.get("repeated_failure_key")
        failure_count = int(state.get("repeated_failure_count", 0))
        capability_updates: dict[str, Any] = {}

        for call in state.get("pending_tool_calls", []):
            tool_name = str(call.get("function", {}).get("name", ""))
            tool_call_id = str(call.get("id", ""))
            arguments_or_error = _parse_arguments(
                tool_name,
                call.get("function", {}).get("arguments", "{}"),
            )
            if isinstance(arguments_or_error, str):
                execution = ToolExecutionResult(
                    observation=arguments_or_error,
                    executed=False,
                    succeeded=False,
                )
                arguments: dict[str, Any] = {}
            else:
                arguments = arguments_or_error
                if tool_name in WRITE_TOOLS:
                    operation_id = _operation_id(
                        str(state.get("run_id", "")),
                        spec.name,
                        tool_call_id,
                    )
                    pending = PendingAction(
                        agent_name=spec.name,
                        tool_name=tool_name,
                        arguments=dict(arguments),
                        operation_id=operation_id,
                    )
                    resume = interrupt(pending.to_dict())
                    decision = resume.get("decision") if isinstance(resume, Mapping) else None
                    if decision not in {"approve", "reject"}:
                        raise ValueError("审批结果必须是 approve 或 reject")
                    if decision == "reject":
                        execution = ToolExecutionResult(
                            observation=format_tool_error(tool_name, "人工拒绝该写操作"),
                            executed=False,
                            succeeded=False,
                        )
                    else:
                        arguments = {**arguments, "operation_id": operation_id}
                        execution = await tool_executor.execute(tool_name, arguments, dict(state))
                else:
                    execution = await tool_executor.execute(tool_name, arguments, dict(state))

            evidence_ids = _extract_evidence_ids(execution.observation) if execution.succeeded else []
            observation = {
                "tool": tool_name,
                "tool_call_id": tool_call_id,
                "arguments": arguments,
                "content": execution.observation,
                "executed": execution.executed,
                "succeeded": execution.succeeded,
                "evidence_ids": evidence_ids,
            }
            observations.append(observation)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "name": tool_name,
                    "content": execution.observation,
                }
            )
            for evidence_id in evidence_ids:
                if not any(str(item.get("id")) == evidence_id for item in evidence):
                    evidence.append(
                        {
                            "id": evidence_id,
                            "type": _evidence_type(tool_name),
                            "source_tool": tool_name,
                        }
                    )
            metrics = record_tool_call(metrics, succeeded=execution.succeeded)
            trace.append(trace_entry(spec.name, f"工具:{tool_name}", execution.observation[:160]))

            current_failure_key = json.dumps(
                [tool_name, arguments, execution.observation],
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            )
            if execution.succeeded:
                failure_key = None
                failure_count = 0
            elif current_failure_key == failure_key:
                failure_count += 1
            else:
                failure_key = current_failure_key
                failure_count = 1

            if capability_updater is not None:
                update_state = {
                    **dict(state),
                    **capability_updates,
                    "messages": messages,
                    "observations": observations,
                    "evidence": evidence,
                }
                requested_updates = capability_updater(update_state, observation)
                if requested_updates:
                    requested_updates = dict(requested_updates)
                    system_prompt = requested_updates.pop("system_prompt", None)
                    if system_prompt is not None and messages:
                        messages[0] = {"role": "system", "content": str(system_prompt)}
                    capability_updates.update(requested_updates)

        patch: dict[str, Any] = {
            "messages": messages,
            "observations": observations,
            "evidence": evidence,
            "pending_tool_calls": [],
            "metrics": metrics,
            "trace": trace[len(state.get("trace", [])) :],
            "repeated_failure_key": failure_key,
            "repeated_failure_count": failure_count,
            **capability_updates,
        }
        if failure_count >= 2:
            patch["result"] = {
                "agent_name": spec.name,
                "status": "stopped",
                "customer_reply": "",
                "internal_note": "相同工具调用连续失败，Agent 已停止。",
                "evidence": evidence,
                "recommended_actions": [],
                "requires_approval": False,
            }
            patch["metrics"] = finish_metrics(
                metrics,
                started_at=float(state.get("started_at", time.monotonic())),
                stop_reason="repeated_tool_failure",
            )
            patch["trace"] = [
                *patch.get("trace", []),
                trace_entry(spec.name, "停止", "重复工具失败"),
            ]
        return patch

    def validate_final(state: AgentSessionState) -> dict[str, Any]:
        content = str(state.get("messages", [])[-1].get("content", ""))
        try:
            candidate = json.loads(content)
            if not isinstance(candidate, dict):
                raise ValueError("最终 JSON 必须是对象")
        except (json.JSONDecodeError, ValueError) as exc:
            issues = [
                {
                    "code": "invalid_json",
                    "message": str(exc),
                    "path": "$",
                }
            ]
            return _retry_or_stop(state, spec, issues)

        issues = validate_agent_result(candidate, state.get("observations", []))
        if issues:
            return _retry_or_stop(state, spec, issues)
        return {
            "result": {"agent_name": spec.name, "status": "complete", **candidate},
            "validation_issues": [],
        }

    def finish(state: AgentSessionState) -> dict[str, Any]:
        return {
            "metrics": finish_metrics(
                state.get("metrics", empty_metrics()),
                started_at=float(state.get("started_at", time.monotonic())),
                stop_reason="complete",
            ),
            "trace": [trace_entry(spec.name, "完成")],
        }

    graph = StateGraph(AgentSessionState)
    graph.add_node("decide", decide)
    graph.add_node("execute_tools", execute_tools)
    graph.add_node("validate_final", validate_final)
    graph.add_node("finish", finish)
    graph.add_edge(START, "decide")
    graph.add_conditional_edges(
        "decide",
        lambda state: "tools" if state.get("pending_tool_calls") else "validate",
        {"tools": "execute_tools", "validate": "validate_final"},
    )
    graph.add_conditional_edges(
        "execute_tools",
        lambda state: "stop"
        if (state.get("result") or {}).get("status") == "stopped"
        else "continue",
        {"continue": "decide", "stop": END},
    )
    graph.add_conditional_edges(
        "validate_final",
        lambda state: "finish" if (state.get("result") or {}).get("status") == "complete" else (
            "stop" if (state.get("result") or {}).get("status") == "stopped" else "retry"
        ),
        {"finish": "finish", "retry": "decide", "stop": END},
    )
    graph.add_edge("finish", END)
    return graph


def _retry_or_stop(
    state: AgentSessionState,
    spec: AgentSpec,
    issues: list[dict[str, str]],
) -> dict[str, Any]:
    observation = {
        "tool": "__final_validation__",
        "tool_call_id": f"validation-{state.get('step_count', 0)}",
        "arguments": {},
        "content": json.dumps(issues, ensure_ascii=False),
        "executed": False,
        "succeeded": False,
        "evidence_ids": [],
    }
    observations = [*state.get("observations", []), observation]
    if int(state.get("step_count", 0)) >= spec.max_steps:
        stopped = {
            "agent_name": spec.name,
            "status": "stopped",
            "customer_reply": "",
            "internal_note": "达到最大决策步数，未生成通过校验的结果。",
            "evidence": list(state.get("evidence", [])),
            "recommended_actions": [],
            "requires_approval": False,
            "validation_issues": issues,
        }
        return {
            "observations": observations,
            "validation_issues": issues,
            "result": stopped,
            "metrics": finish_metrics(
                state.get("metrics", empty_metrics()),
                started_at=float(state.get("started_at", time.monotonic())),
                stop_reason="max_steps",
            ),
        }
    correction = {
        "role": "user",
        "content": f"最终结果未通过校验：{json.dumps(issues, ensure_ascii=False)}。请修正后重试。",
    }
    return {
        "messages": [*state.get("messages", []), correction],
        "observations": observations,
        "validation_issues": issues,
        "pending_tool_calls": [],
    }


def _normalize_response(response: Any) -> dict[str, Any]:
    if isinstance(response, Mapping):
        content = response.get("content") or ""
        calls = response.get("tool_calls") or []
        usage = response.get("usage")
    else:
        message = response.choices[0].message
        content = getattr(message, "content", None) or ""
        calls = getattr(message, "tool_calls", None) or []
        raw_usage = getattr(response, "usage", None)
        usage = (
            {
                "prompt_tokens": getattr(raw_usage, "prompt_tokens", None),
                "completion_tokens": getattr(raw_usage, "completion_tokens", None),
                "total_tokens": getattr(raw_usage, "total_tokens", None),
            }
            if raw_usage is not None
            else None
        )
    return {
        "content": str(content),
        "tool_calls": [_normalize_tool_call(call) for call in calls],
        "usage": dict(usage) if isinstance(usage, Mapping) else None,
    }


def _normalize_tool_call(call: Any) -> dict[str, Any]:
    if isinstance(call, Mapping):
        function = call.get("function", {})
        return {
            "id": str(call.get("id", "")),
            "type": "function",
            "function": {
                "name": str(function.get("name", "")),
                "arguments": str(function.get("arguments", "{}")),
            },
        }
    return {
        "id": str(call.id),
        "type": "function",
        "function": {
            "name": str(call.function.name),
            "arguments": str(call.function.arguments),
        },
    }


def _parse_arguments(tool_name: str, raw: Any) -> dict[str, Any] | str:
    try:
        arguments = json.loads(str(raw or "{}"))
    except json.JSONDecodeError as exc:
        return format_tool_error(tool_name, f"参数不是合法 JSON：{exc.msg}")
    if not isinstance(arguments, dict):
        return format_tool_error(tool_name, "参数必须是 JSON 对象")
    return arguments


def _extract_evidence_ids(observation: str) -> list[str]:
    try:
        payload = json.loads(observation)
    except (json.JSONDecodeError, TypeError):
        return []
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    found: list[str] = []

    def visit(value: Any) -> None:
        if isinstance(value, Mapping):
            if value.get("id"):
                found.append(str(value["id"]))
            for child in value.values():
                if isinstance(child, (Mapping, list)):
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(payload)
    return list(dict.fromkeys(found))


def _evidence_type(tool_name: str) -> str:
    return {
        "get_ticket": "ticket",
        "get_customer": "customer",
        "list_customer_orders": "order",
        "get_subscription": "subscription",
        "search_similar_tickets": "ticket",
    }.get(tool_name, "tool_result")


def _operation_id(run_id: str, agent_name: str, tool_call_id: str) -> str:
    digest = hashlib.sha256(f"{run_id}:{agent_name}:{tool_call_id}".encode("utf-8")).hexdigest()
    return f"op_{digest[:32]}"
