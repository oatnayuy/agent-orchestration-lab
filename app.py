"""客服运营 Copilot 的命令行入口。"""
from __future__ import annotations

import argparse
import asyncio
import json

from agents.debate import build_debate_graph
from agents.handoff import build_handoff_graph
from agents.pipeline import build_pipeline_graph
from agents.supervisor import build_supervisor_graph
from agents.tool_agent import run_mcp_tool_agent


def run(
        mode: str,
        ticket_id: str,
        *,
        max_steps: int = 6,
        approve_write_tools: bool = False,
) -> dict:
    initial = {"ticket_id": ticket_id, "revision_count": 0, "trace": []}
    if mode == "pipeline":
        graph = build_pipeline_graph()
        return graph.invoke(initial)
    if mode == "supervisor":
        graph = build_supervisor_graph()
        return graph.invoke(initial, config={"recursion_limit": 20})
    if mode == "handoff":
        graph = build_handoff_graph()
        return graph.invoke(initial)
    if mode == "debate":
        graph = build_debate_graph()
        return graph.invoke({"ticket_id": ticket_id, "trace": []})
    if mode == "agent":
        return asyncio.run(
            run_mcp_tool_agent(
                ticket_id,
                auto_approve=approve_write_tools,
                max_steps=max_steps,
            )
        )
    raise ValueError(f"未知运行模式：{mode}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="客服运营 Copilot", add_help=False)
    parser._positionals.title = "位置参数"
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示帮助并退出")
    parser.add_argument("ticket_id", nargs="?", default="T-1001", help="要处理的客服工单 ID")
    parser.add_argument(
        "--mode",
        choices=["pipeline", "supervisor", "handoff", "debate", "agent"],
        default="pipeline",
        help="运行模式：固定 SOP、动态 Supervisor、专家交接、结构化辩论或 MCP 单 Agent",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=6,
        help="单 Agent 最大模型决策步数（默认：6）",
    )
    parser.add_argument(
        "--approve-write-tools",
        action="store_true",
        help="允许单 Agent 执行需要人工审批的写工具；默认不允许",
    )
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    result = run(
        args.mode,
        args.ticket_id,
        max_steps=args.max_steps,
        approve_write_tools=args.approve_write_tools,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
