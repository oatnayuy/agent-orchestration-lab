"""客服 Agent 学习实验的异步命令行入口。"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from langgraph.types import Command

from agents.debate import build_debate_graph
from agents.handoff import build_handoff_graph
from agents.pipeline import build_pipeline_graph
from agents.single_agent import build_single_agent_graph, initial_single_agent_state
from agents.supervisor import build_supervisor_graph
from config import load_settings
from domain.models import RunEnvelope, RunMetrics
from runtime.checkpoint import postgres_checkpointer, setup_postgres_checkpoint
from runtime.mcp_client import MCPToolExecutor
from runtime.role_runner import RuntimeRoleRunner

MODES = ("pipeline", "supervisor", "handoff", "debate", "agent")
SCENARIOS = {
    "pipeline": "standard_refund",
    "supervisor": "cross_domain",
    "handoff": "technical_subscription",
    "debate": "high_risk_refund",
    "agent": "general_baseline",
}


def make_run_id() -> str:
    return f"run_{uuid.uuid4().hex}"


def envelope_from_state(
    state: dict[str, Any],
    *,
    run_id: str,
    mode: str,
    ticket_id: str,
) -> dict[str, Any]:
    interrupts = state.get("__interrupt__") or []
    pending_action = getattr(interrupts[0], "value", None) if interrupts else None
    raw_metrics = state.get("metrics") if isinstance(state.get("metrics"), dict) else {}
    metric_fields = RunMetrics.__dataclass_fields__
    metrics = RunMetrics(**{key: value for key, value in raw_metrics.items() if key in metric_fields})
    result = state.get("result") if isinstance(state.get("result"), dict) else None
    if pending_action is not None:
        status = "waiting_approval"
    elif result and result.get("status") == "stopped":
        status = "stopped"
    elif result:
        status = "complete"
    else:
        status = "failed"
    return RunEnvelope(
        run_id=run_id,
        mode=mode,
        scenario=SCENARIOS[mode],
        ticket_id=ticket_id,
        status=status,
        result=result,
        pending_action=pending_action,
        metrics=metrics,
        diagnostics=_diagnostics(mode, state),
        trace=tuple(state.get("trace") or ()),
    ).to_dict()


def _diagnostics(mode: str, state: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "pipeline": ("review", "revision_count"),
        "supervisor": ("completed_agents", "delegation_count", "review"),
        "handoff": ("handoff_count", "visited_edges"),
        "debate": ("verdict", "judge_issues"),
        "agent": ("skill_names", "allowed_tools", "allowed_order_ids"),
    }[mode]
    return {key: state[key] for key in keys if key in state}


async def run_mode(
    *,
    mode: str,
    ticket_id: str,
    run_id: str,
    chat_fn: Any,
    tool_executor: Any,
    checkpointer: Any,
    request: str = "",
    resume_decision: str | None = None,
) -> dict[str, Any]:
    config = {
        "configurable": {"thread_id": f"{run_id}:{mode}"},
        "recursion_limit": 40,
    }
    command: Command | None = None
    if resume_decision is not None:
        if resume_decision not in {"approve", "reject"}:
            raise ValueError("resume_decision 必须是 approve 或 reject")
        command = Command(resume={"decision": resume_decision})

    if mode == "agent":
        graph = build_single_agent_graph(chat_fn=chat_fn, tool_executor=tool_executor).compile(
            checkpointer=checkpointer
        )
        graph_input: Any = command or initial_single_agent_state(run_id, ticket_id, request)
    else:
        role_runner = RuntimeRoleRunner(
            chat_fn=chat_fn,
            tool_executor=tool_executor,
            checkpointer=checkpointer,
        )
        if mode == "pipeline":
            graph = build_pipeline_graph(role_runner=role_runner, checkpointer=checkpointer)
            initial = {
                "run_id": run_id,
                "mode": mode,
                "scenario": SCENARIOS[mode],
                "ticket_id": ticket_id,
                "request": request,
                "evidence": [],
                "agent_results": {},
                "revision_count": 0,
                "metrics": {},
                "trace": [],
            }
        elif mode == "supervisor":
            graph = build_supervisor_graph(role_runner=role_runner, checkpointer=checkpointer)
            initial = {
                "run_id": run_id,
                "mode": mode,
                "scenario": SCENARIOS[mode],
                "ticket_id": ticket_id,
                "request": request,
                "evidence": [],
                "completed_agents": [],
                "agent_results": {},
                "delegation_count": 0,
                "metrics": {},
                "trace": [],
            }
        elif mode == "handoff":
            graph = build_handoff_graph(role_runner=role_runner, checkpointer=checkpointer)
            initial = {
                "run_id": run_id,
                "mode": mode,
                "scenario": SCENARIOS[mode],
                "ticket_id": ticket_id,
                "request": request,
                "active_agent": "technical_specialist",
                "evidence": [],
                "handoff_count": 0,
                "visited_edges": [],
                "metrics": {},
                "trace": [],
            }
        elif mode == "debate":
            graph = build_debate_graph(role_runner=role_runner, checkpointer=checkpointer)
            initial = {
                "run_id": run_id,
                "mode": mode,
                "scenario": SCENARIOS[mode],
                "ticket_id": ticket_id,
                "request": request,
                "evidence": [],
                "positions": {},
                "metrics": {},
                "trace": [],
            }
        else:
            raise ValueError(f"未知运行模式: {mode}")
        graph_input = command or initial

    state = await graph.ainvoke(graph_input, config=config)
    return envelope_from_state(
        state,
        run_id=run_id,
        mode=mode,
        ticket_id=ticket_id,
    )


async def run_live(
    *,
    mode: str,
    ticket_id: str,
    run_id: str,
    request: str = "",
    resume_decision: str | None = None,
) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from runtime.llm import chat

    settings = load_settings()
    project_root = Path(__file__).resolve().parent
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server", "--transport", "stdio"],
        cwd=project_root,
    )
    async with postgres_checkpointer(settings.postgres.checkpoint_dsn) as checkpointer:
        async with stdio_client(server) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                listed = await session.list_tools()
                executor = MCPToolExecutor(session, listed.tools)
                return await run_mode(
                    mode=mode,
                    ticket_id=ticket_id,
                    run_id=run_id,
                    chat_fn=chat,
                    tool_executor=executor,
                    checkpointer=checkpointer,
                    request=request,
                    resume_decision=resume_decision,
                )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="客服 Agent 编排学习实验")
    parser.add_argument("ticket_id", nargs="?", default="T-PIPELINE", help="客服工单 ID")
    parser.add_argument("--mode", choices=MODES, default="pipeline", help="运行模式")
    parser.add_argument("--run-id", help="新运行的固定 ID；省略时自动生成")
    parser.add_argument("--request", default="", help="补充给 Agent 的用户请求")
    parser.add_argument("--resume", metavar="RUN_ID", help="恢复等待人工审批的运行")
    decision = parser.add_mutually_exclusive_group()
    decision.add_argument("--approve", action="store_true", help="批准当前中断的写操作")
    decision.add_argument("--reject", action="store_true", help="拒绝当前中断的写操作")
    parser.add_argument(
        "--setup-checkpoint",
        action="store_true",
        help="只初始化 LangGraph PostgreSQL Checkpoint 表",
    )
    args = parser.parse_args(argv)
    if (args.approve or args.reject) and not args.resume:
        parser.error("--approve/--reject 必须与 --resume RUN_ID 一起使用")
    if args.resume and not (args.approve or args.reject):
        parser.error("--resume RUN_ID 必须同时指定 --approve 或 --reject")
    if args.resume and args.run_id:
        parser.error("--resume 与 --run-id 不能同时使用")
    return args


def main() -> None:
    args = parse_args()
    settings = load_settings()
    if args.setup_checkpoint:
        asyncio.run(setup_postgres_checkpoint(settings.postgres.checkpoint_dsn))
        print(json.dumps({"status": "checkpoint_ready"}, ensure_ascii=False))
        return
    run_id = args.resume or args.run_id or make_run_id()
    decision = "approve" if args.approve else "reject" if args.reject else None
    result = asyncio.run(
        run_live(
            mode=args.mode,
            ticket_id=args.ticket_id,
            run_id=run_id,
            request=args.request,
            resume_decision=decision,
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
