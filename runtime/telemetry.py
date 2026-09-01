"""Provider-neutral 的 Agent 运行指标累积。"""
from __future__ import annotations

import time
from typing import Any, Mapping


def empty_metrics() -> dict[str, Any]:
    return {
        "model_calls": 0,
        "prompt_tokens": None,
        "completion_tokens": None,
        "total_tokens": None,
        "tool_calls": 0,
        "tool_failures": 0,
        "retries": 0,
        "elapsed_ms": 0.0,
        "stop_reason": "",
    }


def record_model_call(metrics: Mapping[str, Any], usage: Mapping[str, Any] | None) -> dict[str, Any]:
    updated = dict(metrics)
    updated["model_calls"] = int(updated.get("model_calls", 0)) + 1
    usage = usage or {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = usage.get(key)
        if value is None:
            continue
        previous = updated.get(key)
        updated[key] = int(value) + (int(previous) if previous is not None else 0)
    return updated


def record_tool_call(metrics: Mapping[str, Any], *, succeeded: bool) -> dict[str, Any]:
    updated = dict(metrics)
    updated["tool_calls"] = int(updated.get("tool_calls", 0)) + 1
    if not succeeded:
        updated["tool_failures"] = int(updated.get("tool_failures", 0)) + 1
    return updated


def finish_metrics(
    metrics: Mapping[str, Any],
    *,
    started_at: float,
    stop_reason: str,
) -> dict[str, Any]:
    updated = dict(metrics)
    updated["elapsed_ms"] = max(0.0, (time.monotonic() - started_at) * 1000)
    updated["stop_reason"] = stop_reason
    return updated
